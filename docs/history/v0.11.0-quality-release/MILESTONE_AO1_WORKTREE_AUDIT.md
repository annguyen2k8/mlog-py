# Milestone AO1 — Working Tree Integrity & Formatting Audit

- **Date**: 2026-12-24
- **Repository**: `/data/data/com.termux/files/home/mlog-project/mlog-py`
- **Mode**: Read-only audit (no staging, commits, pushes, resets, restores, stashes, cleans, or formatter writes)
- **HEAD / Branch / Upstream**: `main` (`origin/main`) at `139557110b96a002f765162768c19963ac8ad685` (tag `v0.10.0`)
- **Prior Milestones**: AK (`PARTIAL COMPATIBILITY`) | AL (`VERIFIED WITH LIMITATIONS`) | AM (`DISCOVERY FIX VERIFIED — CI POLICY PENDING`) | AN (`PARTIAL — REMOTE CI PENDING`)
- **Final Verdict**: **`FORMATTING CHANGES REQUIRE USER DECISION`**

---

## 1. Executive Summary

At preflight, the working tree contained **226** `git status --short` entries: **214** modified `.py`/`.pyi` files, **5** modified non-`.py`/`.pyi` files, and **7** untracked files. Separating out the **4** known AL/AM `.py` files (`run_tests.py`, `tests/test_harness_classpath.py`, and the mixed `mlog/mindustry_discovery.py` / `src/mindustry_discovery.py`) isolates the exact **210** purely external `.py`/`.pyi` modifications.

**Key findings:**

1. **Origin confirmed as unconfigured default `isort .`:**
   - Timestamps cluster at **`2026-12-24 19:44:39`–`49 +0700`** (between `.github/workflows/ci.yml` at `19:44:13` and `docs/MILESTONE_AN_CI_IMPLEMENTATION.md` at `19:47:16`).
   - At preflight, `isort --check-only .` exited **`0`** (`Skipped 4 files`).
   - Neither `isort` nor `ruff` is declared in `requirements-dev.txt` or configured in `pyproject.toml`, `ruff.toml`, `.ruff.toml`, `setup.cfg`, or `.isort.cfg`.
2. **Zero semantic, comment, directive, or type-annotation regressions found in the 210 external edits:**
   - Every single external diff is strictly limited to `import`/`from ... import` statement formatting, reordering/regrouping inside contiguous import runs, or blank lines within 2 lines of an import.
   - `0` imports moved past executable code; `0` comments changed or reordered; `0` `# noqa`/`# type:`/`# isort:` directives altered; `0` non-blank changes outside import statements; `0` blank-line changes `> 2` lines from an import.
   - `py_compile` (`203/203`), `importlib` (`31/31`), `compiler.py --help`, focused tests (`84/84`), `tests/test_imports_and_stub.py` (`21/21`, see disclosure below), and `git diff --check` (`0`) all passed.
3. **Why these changes still require a user decision (do NOT merge blindly):**
   - **Generated-stub SSOT conflict:** Default `isort` modified **7 generated `.pyi` stubs** (`mlog.pyi`, `src/mlog.pyi`, `mlog/__init__.pyi`, `mlog/content/__init__.pyi`, `src/content/__init__.pyi`, `mlog/mlog_registry.pyi`, `src/mlog_registry.pyi`), directly conflicting with `python -m mlog.metadata` output.
   - **Ruff regressions:** Default `isort` (line length 79, hanging-grid `multi_line_output=0`) disagrees with Ruff's `I001` rules (net **+3** files failing `I001`: **62** newly introduced, **59** fixed) and increased Ruff `E402` from **65 → 177** (**+112**) strictly in `mlog/__init__.py` (`17 → 73`) and `src/mlog.py` (`17 → 73`) by splitting parenthesized imports below `_cli_print = builtins.print`.
   - **Mixed hunks in AL/AM files:** `mlog/mindustry_discovery.py` and `src/mindustry_discovery.py` each contain **1** external `isort` blank-line deletion at line 29 mixed alongside the intentional AL/AM edits.
   - **Out-of-scope churn:** 210+ unrelated files inflate review noise across AK–AN without any repo lint/format policy.

> [!IMPORTANT]
> **Disclosure — unintended stub regeneration during AO1 test run:** Running `python -m unittest -v tests/test_imports_and_stub.py` invoked `test_python_m_mlog_metadata_entrypoint` (`tests/test_imports_and_stub.py:515-525`), which executes `python -m mlog.metadata` and writes the 7 generated `.pyi` stubs on disk back to their canonical `HEAD` bytes (`sha256` restored: `6840f6dd0565f3ba`, `46c8add4a415bcdc`, `97a8471b310c03c8`). Because `unittest` runs alphabetically, that method executes *before* `test_registry_and_submodule_stubs_in_sync_and_complete` and `test_single_source_of_truth_stub_in_sync`, masking the `isort`-induced stub drift during a single test run. Immediately afterward, `isort --check-only .` exited **`1`** on **exact match: those 7 generated `.pyi` files**. No other files were touched by any AO1 verification command; current `git status --short` count is **219** (212 modified tracked + 7 untracked). All pre-test diff metrics for those 7 stubs were captured in scratch JSON before running `test_imports_and_stub.py`.

---

## 2. Preflight Snapshot

| Field | Value |
| --- | --- |
| Branch / Upstream | `main` tracking `[origin/main]` |
| `HEAD` commit | `139557110b96a002f765162768c19963ac8ad685` (`docs(release): finalize mlog-py 0.10.0 release documentation`, tag `v0.10.0`) |
| Other local branches | `feature/array` (`f97cc94`), `feature/aug-assign` (`e91a39c`), `feature/constant-folding` (`937e165`) |
| Preflight `git status --short` | **226** entries (`219` modified tracked: `214` `.py`/`.pyi` + `5` other; `7` untracked) |
| Post-`test_imports_and_stub.py` status | **219** entries (`212` modified tracked: `207` `.py`/`.pyi` + `5` other; `7` untracked) — 7 generated stubs match `HEAD` |
| `AGENTS.md` | Unmodified |
| `../Mindustry` | Unmodified (not touched in AO1) |
| Compiler / decompiler behavior | Unmodified |

### Modification Timestamp Clusters (Preflight, 226 entries)

| Timestamp (`+0700`) | Count | Files |
| --- | ---: | --- |
| `2026-12-24 17:56` | 1 | `docs/MILESTONE_AK_MINDUSTRY_160_9_COMPATIBILITY.md` |
| `2026-12-24 18:02` | 2 | `run_tests.py`, `tools/harness/MindustryHarness.java` |
| `2026-12-24 18:23` | 1 | `docs/MILESTONE_AL_MINDUSTRY_160_9_VERIFICATION.md` |
| `2026-12-24 18:51` | 1 | `tests/test_harness_classpath.py` |
| `2026-12-24 18:54` | 1 | `docs/MILESTONE_AM_BASELINE_POLICY.md` |
| `2026-12-24 19:44` | 215 | `.github/workflows/ci.yml`, `.github/workflows/mindustry-v160-9.yml`, `tests/test_milestone_al_jvm.py`*, + **212** `.py`/`.pyi` files touched by `isort` (210 purely external + `mlog/mindustry_discovery.py` + `src/mindustry_discovery.py`) |
| `2026-12-24 19:45` | 2 | `docs/adr/README.md`, `docs/adr/0006-mindustry-baseline-policy.md` |
| `2026-12-24 19:47` | 3 | `.agents/memory/handoff.md`, `docs/HANDOFF.md`, `docs/MILESTONE_AN_CI_IMPLEMENTATION.md` |

\*`tests/test_milestone_al_jvm.py` is untracked (created in AL, then touched by `isort`? Note: untracked file timestamp is `19:44`, confirming it was in the repo when `isort .` ran).

---

## 3. Classification Counts (Preflight 214 Modified `.py`/`.pyi` Files)

| Classification | All 214 Modified `.py`/`.pyi` | 210 Purely External `.py`/`.pyi` |
| --- | ---: | ---: |
| `IMPORT_SORTING_ONLY` | **91** | **91** |
| `WHITESPACE_OR_LINE_WRAPPING_ONLY` | **112** | **112** |
| `COMMENT_OR_DOCSTRING_CHANGE` | **0** | **0** |
| `TYPE_ANNOTATION_CHANGE` | **0** | **0** |
| `GENERATED_STUB_CHANGE` | **7** | **7** |
| `CODE_OR_SEMANTIC_CHANGE` | **2** | **0** |
| `MIXED_OR_UNCERTAIN` | **2** | **0** |
| **Total** | **214** | **210** |

### Breakdown by Directory Area (All 214)

| Area | `IMPORT_SORTING_ONLY` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `GENERATED_STUB_CHANGE` | `CODE_OR_SEMANTIC_CHANGE` | `MIXED_OR_UNCERTAIN` | Total |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `root` (`compiler.py`, `mlog.pyi`, `run_tests.py`) | 0 | 1 | 1 | 1 | 0 | **3** |
| `mlog/` | 19 | 16 | 3 | 0 | 1 | **39** |
| `src/` | 20 | 15 | 3 | 0 | 1 | **39** |
| `tests/` | 48 | 71 | 0 | 1 | 0 | **120** |
| `examples/` | 4 | 7 | 0 | 0 | 0 | **11** |
| `tools/` | 0 | 2 | 0 | 0 | 0 | **2** |
| **Total** | **91** | **112** | **7** | **2** | **2** | **214** |

*(Note: `mlog/` vs `src/` differ by 1 in `IMPORT_SORTING_ONLY`/`WHITESPACE_OR_LINE_WRAPPING_ONLY` solely because `mlog/__init__.pyi` lives under `mlog/` while `src/mlog.py` mirrors `mlog/__init__.py`, and `mlog/__main__.py` exists only in `mlog/`.)*

### Exact Attention Files Checked

| Path | Result |
| --- | --- |
| `compiler.py` | `+1/-0` blank line inserted between `import sys` and `from mlog import main` (`WHITESPACE_OR_LINE_WRAPPING_ONLY`) |
| `mlog/compiler.py` / `src/compiler.py` | Reordered/wrapped `from .mlog_registry import (...)`, `from .parser import (...)`, moved `.allocator`/`.constants` above `.content` (`IMPORT_SORTING_ONLY`, AST-equivalent) |
| `mlog/__init__.py` / `src/mlog.py` | `+93/-159`: reordered & expanded imports below `_cli_print = builtins.print` — **no** import moved past `_cli_print`, but triggered **+56 `E402` violations each** in Ruff |
| `mlog/mindustry_discovery.py` / `src/mindustry_discovery.py` | `MIXED_OR_UNCERTAIN`: intentional AL (`UnitAssembler` classes) + AM (`_looks_like_arc_checkout`) edits **plus** 1 external `isort` blank-line deletion at line 29 |
| `mlog/beta/__init__.pyi` / `src/beta/__init__.pyi` | `+2/-1` line wrapping of `from typing import (...)` (`WHITESPACE_OR_LINE_WRAPPING_ONLY`, mirror-identical) |
| `mlog/decompiler/__init__.pyi` / `src/decompiler/__init__.pyi` | `+71/-94` import rewrapping/reordering only (`IMPORT_SORTING_ONLY`, mirror-identical) |
| `mlog.pyi`, `src/mlog.pyi`, `mlog/__init__.pyi` | `GENERATED_STUB_CHANGE` (`+52/-7` at preflight): expanded `mlog.content_*` imports above relative `.` imports; **regenerated back to `HEAD` by `test_imports_and_stub.py`** |
| `mlog/content/__init__.pyi`, `src/content/__init__.pyi` | `GENERATED_STUB_CHANGE` (`+2/-1` at preflight): `typing` import wrap; **regenerated back to `HEAD` by `test_imports_and_stub.py`** |
| `mlog/mlog_registry.pyi`, `src/mlog_registry.pyi` | `GENERATED_STUB_CHANGE` (`+1/-0` at preflight): blank line after import; **regenerated back to `HEAD` by `test_imports_and_stub.py`** |
| `tools/build_harness.py` | `+2/-4` hanging-indent rewrap of `from src.mindustry_validator import (...)` inside `test_harness()` (`WHITESPACE_OR_LINE_WRAPPING_ONLY`) |
| `run_tests.py` | `+1/-0` adding `"test_milestone_al_jvm"` to `JVM_TEST_MODULES` (`CODE_OR_SEMANTIC_CHANGE`, intentional AL) |
| `tests/test_harness_classpath.py` | `+164/-0` adding 4 Arc Gradle cache regression tests (`CODE_OR_SEMANTIC_CHANGE`, intentional AM) |

---

## 4. Ruff & isort Validation

### Tool Availability & Project Configuration

| Tool | Executable | Declared in `requirements-dev.txt`? | Repo / Global Config |
| --- | --- | :---: | --- |
| `ruff` | `/data/data/com.termux/files/usr/bin/ruff` (`0.17.6`) | **No** (only `build>=1.0`, `mypy>=1.0`) | None (`pyproject.toml`, `ruff.toml`, `.ruff.toml`, `setup.cfg`, `~/.config/ruff/` all absent) |
| `isort` | `/data/data/com.termux/files/usr/bin/isort` (`9.0.2`) | **No** | None (`.isort.cfg`, `setup.cfg`, `[tool.isort]`, `~/.isort.cfg` all absent) |

### Exact Command Results

| Command | Exit | Result |
| --- | :---: | --- |
| `isort --check-only .` (preflight, before stub regeneration) | `0` | Passed; `Skipped 4 files` (`build`, `.git`, `dist`, `.mypy_cache`) |
| `isort --check-only .` (after `test_imports_and_stub.py` regenerated 7 stubs) | `1` | Failed on **exact 7 generated `.pyi` stubs**: `mlog.pyi`, `src/mlog.pyi`, `mlog/__init__.pyi`, `mlog/content/__init__.pyi`, `src/content/__init__.pyi`, `mlog/mlog_registry.pyi`, `src/mlog_registry.pyi` |
| `ruff check . --statistics` | `1` | **8,548** errors across Ruff 0.17.6 default ruleset (`1,086` auto-fixable; includes `4129 UP006`, `866 UP045`, `629 UP007`, `557 FA100`, `491 F401`, `333 UP035`, `188 I001`, `13 F821`, `1 E902`) |
| `ruff check . --isolated --select E4,E7,E9,F --statistics` | `1` | **885** errors (`491 F401`, `177 E402`, `121 E741`, `44 F811`, `16 E701`, `13 F541`, `13 F821`, `8 F841`, `1 E902`, `1 F403`) |
| `ruff check . --select E902,F821` | `1` | **14** pre-existing errors in untouched files: 13 `F821` in `examples/decompiler/bitwise.py` & `examples/decompiler/min_max.py` (illustrative snippets) + 1 `E902` non-UTF-8 in `tests/fixtures/3-7segments.py` |

### Pre-Existing vs Externally Introduced Ruff Violations (214 Originally Modified Files)

| Rule Set | `HEAD` | Working Tree | Delta | Attribution |
| --- | ---: | ---: | ---: | --- |
| `E402` | `65` | **`177`** | **`+112`** | **Introduced by external `isort`** in `mlog/__init__.py` (`17 → 73`) and `src/mlog.py` (`17 → 73`) |
| `E701`, `E741`, `F401`, `F541`, `F811`, `F841` | `16, 72, 477, 13, 44, 7` | identical | `0` | Pre-existing |
| `I001` (file count among 214 files) | `148` | **`151`** | **`+3` files** | **62 newly introduced**, **59 fixed** — default `isort` (line length 79, hanging-grid) conflicts with Ruff `I001` (line length 88, vertical) |
| `I001` (repo-wide after stub regen) | — | `190` violations across `152` files | — | `144` currently modified + `8` untouched |

---

## 5. Behavioral, Mirror & Stub Parity Verification

| Check | Result | Details |
| --- | --- | --- |
| `git diff --check` | **PASS** (`0`) | Zero trailing whitespace or conflict markers |
| AST non-import/non-blank diff scan (`207` currently modified `.py`/`.pyi`) | **PASS** | Only the **4** known AL/AM files (`mlog/mindustry_discovery.py`, `src/mindustry_discovery.py`, `run_tests.py`, `tests/test_harness_classpath.py`) contain any non-blank change outside `ast.Import` / `ast.ImportFrom` |
| Blank-line-distance scan (`> 2` lines from any import) | **PASS** | `[]` (zero blank lines changed away from imports) |
| Comment & directive check (`# noqa`, `# type:`, `# isort:`, `# pyright:`, `# mypy:`) | **PASS** | `0` changed or reordered across all 210 external files |
| `py_compile` across all `203` currently modified `.py` files | **PASS** | `203/203` compiled cleanly (`0` errors) |
| `importlib.import_module` across `31` core/mirror/decompiler/content modules | **PASS** | `31/31` imported cleanly |
| `python compiler.py --help` | **PASS** | Exit `0` |
| `python -m unittest tests/test_harness_classpath.py tests/test_phase1a.py tests/test_public_api_contracts.py tests/test_registry.py` | **PASS** | **`84/84`** passed (`11.439s`) |
| `python -m unittest -v tests/test_imports_and_stub.py` | **PASS*** | **`21/21`** passed (`8.621s`) — *side effect: regenerated the 7 generated `.pyi` stubs back to `HEAD` |
| Mirror parity (`mlog/` ↔ `src/`) | **PASS** | `50` shared: `48` byte-identical, `2` expected entry-point diffs (`__init__.py`, `mlog.py`); `ONLY_MLOG=['__init__.pyi', '__main__.py', 'py.typed']`; `ONLY_SRC=['mlog.pyi']` |
| `.pyi` mirror parity (`beta`, `decompiler`, `content`, `mlog_registry`) | **PASS** | All 4 pairs byte-identical |
| Generated-stub SSOT parity (preflight) | **FAIL (preflight)** | All 7 stubs matched `HEAD` (`generate_*_pyi()`), **not** the `isort`-modified disk copies |
| Generated-stub SSOT parity (post-`test_imports_and_stub.py`) | **PASS (now == `HEAD`)** | `mlog.pyi` / `src/mlog.pyi` / `mlog/__init__.pyi`: `6840f6dd0565f3ba`; `mlog/content/__init__.pyi` / `src/content/__init__.pyi`: `46c8add4a415bcdc`; `mlog/mlog_registry.pyi` / `src/mlog_registry.pyi`: `97a8471b310c03c8` |

---

## 6. Milestone Scope Inventory (All Working-Tree Changes)

| Scope | Files | Notes |
| --- | --- | --- |
| **AK** — Compatibility audit | `docs/MILESTONE_AK_MINDUSTRY_160_9_COMPATIBILITY.md` (untracked) | Read-only audit report |
| **AL** — Harness & JVM verification | `tools/harness/MindustryHarness.java` (modified), `run_tests.py` (modified), `tests/test_milestone_al_jvm.py` (untracked), `docs/MILESTONE_AL_MINDUSTRY_160_9_VERIFICATION.md` (untracked), plus `UnitAssembler` additions inside `mlog/mindustry_discovery.py` & `src/mindustry_discovery.py` | Mixed with AM & 1 external `isort` blank-line hunk in discovery files |
| **AM** — Discovery fix & policy | `tests/test_harness_classpath.py` (modified), `docs/MILESTONE_AM_BASELINE_POLICY.md` (untracked), plus `_looks_like_arc_checkout()` fix inside `mlog/mindustry_discovery.py` & `src/mindustry_discovery.py` | Mixed with AL & 1 external `isort` blank-line hunk in discovery files |
| **AN** — CI workflows & ADR-006 | `.github/workflows/ci.yml` (modified), `.github/workflows/mindustry-v160-9.yml` (untracked), `docs/adr/0006-mindustry-baseline-policy.md` (untracked), `docs/adr/README.md` (modified), `docs/MILESTONE_AN_CI_IMPLEMENTATION.md` (untracked) | Option B CI strategy |
| **AO1** — Worktree audit & handoffs | `docs/MILESTONE_AO1_WORKTREE_AUDIT.md` (new), `docs/HANDOFF.md` (modified), `.agents/memory/handoff.md` (modified) | Current audit deliverables |
| **External `isort` formatting** | **203** currently modified `.py`/`.pyi` files (was **210** at preflight before 7 generated stubs were regenerated to `HEAD`) + **1** blank-line removal at L29 in both `mlog/mindustry_discovery.py` and `src/mindustry_discovery.py` | No evidence of intentional AK–AN attribution |
| **Other / unexplained** | None | All 226 preflight entries accounted for |

---

## 7. Semantic-Risk Findings

1. **No direct runtime semantic regression** was detected in the 210 external `isort` edits (every modified module parsed, compiled, imported, and passed AST equivalence inside contiguous import runs).
2. **Low/moderate tooling & SSOT risks if retained as-is:**
   - **Generated-stub contract violation:** Retaining `isort` edits on the 7 generated `.pyi` files directly conflicts with `python -m mlog.metadata` and fails SSOT equality assertions unless masked by test execution order.
   - **Masked drift bug in `tests/test_imports_and_stub.py`:** `test_python_m_mlog_metadata_entrypoint` mutates the live repo stubs before `test_single_source_of_truth_stub_in_sync` and `test_registry_and_submodule_stubs_in_sync_and_complete` run. Follow-up recommended: run `generate_*_pyi()` checks before regeneration or test regeneration in an isolated temp directory.
   - **Unconfigured linter churn:** Retaining default `isort` introduces **+112 `E402`** warnings and net **+3 `I001`** files under Ruff, with no repository configuration enforcing either tool.

---

## 8. Proposed Integration & Commit Plan (For AO2 — Do NOT Execute Yet)

### Recommendation on the 210 External Formatting Changes

**Recommended Option 1 (Revert external formatting):** Revert the remaining 203 external `isort`-only modifications and the 2 extraneous blank-line deletions (L29 in `mlog/mindustry_discovery.py` and `src/mindustry_discovery.py`) **only after explicit user approval** in AO2. The 7 generated stubs are already back at `HEAD`. This keeps AK–AN diffs small, clean, and free of unconfigured linter churn.

*(Alternative Option 2 — Separate formatting commit: Only if the user explicitly wants import sorting repo-wide, first commit an explicit `[tool.ruff]` or `[tool.isort]` config excluding generated `.pyi` stubs and `mlog/__init__.py` / `src/mlog.py` E402 patterns, then run that single tool in a separate standalone commit after AK–AN land.)*

### Exact Commit Order (AK–AN, clean scoped commits)

| # | Commit | Exact Files | Depends On |
| ---: | --- | --- | --- |
| 1 | `feat(discovery): verify UnitAssembler classes and distinguish Arc Gradle caches` | `mlog/mindustry_discovery.py`, `src/mindustry_discovery.py`, `tests/test_harness_classpath.py` *(after removing L29 external blank-line deletion)* | — |
| 2 | `test(jvm): add UnitAssembler @config differential harness and AL test` | `tools/harness/MindustryHarness.java`, `run_tests.py`, `tests/test_milestone_al_jvm.py` | Commit 1 (`UnitAssembler` required classes) |
| 3 | `ci: add required v160.7 JVM job and isolated v160.9 workflow (Option B)` | `.github/workflows/ci.yml`, `.github/workflows/mindustry-v160-9.yml` | Commits 1–2 (uses AM cache-root fix & AL test) |
| 4 | `docs: record ADR-006 and milestone AK-AO1 reports` | `docs/adr/0006-mindustry-baseline-policy.md`, `docs/adr/README.md`, `docs/MILESTONE_AK_MINDUSTRY_160_9_COMPATIBILITY.md`, `docs/MILESTONE_AL_MINDUSTRY_160_9_VERIFICATION.md`, `docs/MILESTONE_AM_BASELINE_POLICY.md`, `docs/MILESTONE_AN_CI_IMPLEMENTATION.md`, `docs/MILESTONE_AO1_WORKTREE_AUDIT.md`, `docs/HANDOFF.md`, `.agents/memory/handoff.md` | Commits 1–3 |

**Excluded / Separately Reviewed:**
- The 203 currently modified external `isort`-only `.py`/`.pyi` files (recommend reverting in AO2 upon approval).
- Any future fix for `tests/test_imports_and_stub.py`'s in-place stub regeneration ordering (separate follow-up PR).
- Any future `requirements-dev.txt` + `[tool.ruff]`/`[tool.isort]` adoption (separate follow-up PR).
- The 9 Mindustry-dependent tests outside `JVM_TEST_MODULES` noted in AM/AN (separate follow-up PR).

---

## 9. Unresolved External Modifications & Required User Decisions Before AO2

1. **External formatting disposition:** Confirm **Option 1** (revert the 203 remaining external `isort` files + L29 blank-line deletions in both discovery files) **or** **Option 2** (keep in a separate formatting commit with explicit config excluding generated `.pyi` stubs).
2. **AO2 commit/push authorization:** Confirm whether AO2 may execute the 4 scoped AK–AN commits above, push to `origin/main`, and trigger remote CI verification (`jvm-v160-7` cold + warm cache + manual `mindustry-v160-9.yml` dispatch).
3. **Optional tooling policy:** Decide whether to adopt `ruff` or `isort` in `requirements-dev.txt` / `pyproject.toml` (and exclude generated `.pyi` stubs), or keep `build` + `mypy` only.
4. **Optional test-hygiene follow-up:** Decide whether to fix `test_python_m_mlog_metadata_entrypoint` ordering/isolation in `tests/test_imports_and_stub.py`.

---

## 10. Complete Inventory (Preflight 214 Modified `.py`/`.pyi` Files)

| File | Classification | Diff (`+/-`) | Notes |
| --- | --- | :---: | --- |
| `compiler.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+1/-0` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `examples/compiler/block_vs_variable.py` | `IMPORT_SORTING_ONLY` | `+1/-1` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `examples/compiler/content_aware_dsl.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+2/-1` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `examples/compiler/reactor_safety.py` | `IMPORT_SORTING_ONLY` | `+1/-1` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `examples/compiler/special_constants.py` | `IMPORT_SORTING_ONLY` | `+1/-1` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `examples/compiler/unit_operations.py` | `IMPORT_SORTING_ONLY` | `+1/-7` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `examples/content_validation.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+1/-4` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `examples/cross_module_interprocedural_analysis.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+2/-7` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `examples/dataflow_content_analysis.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+1/-5` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `examples/explainable_analysis.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+2/-7` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `examples/incremental_analysis.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+2/-7` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `examples/interprocedural_content_analysis.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+2/-7` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `mlog.pyi` | `GENERATED_STUB_CHANGE` | `+52/-7` | Regenerated to HEAD by `test_imports_and_stub.py` during AO1 |
| `mlog/__init__.py` | `IMPORT_SORTING_ONLY` | `+93/-159` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `mlog/__init__.pyi` | `GENERATED_STUB_CHANGE` | `+52/-7` | Regenerated to HEAD by `test_imports_and_stub.py` during AO1 |
| `mlog/__main__.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+1/-0` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `mlog/beta/__init__.pyi` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+2/-1` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `mlog/comments.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+0/-1` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `mlog/compiler.py` | `IMPORT_SORTING_ONLY` | `+16/-41` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `mlog/constants.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+0/-1` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `mlog/content/__init__.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+7/-27` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `mlog/content/__init__.pyi` | `GENERATED_STUB_CHANGE` | `+2/-1` | Regenerated to HEAD by `test_imports_and_stub.py` during AO1 |
| `mlog/content/registry.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+10/-48` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `mlog/content_analyzer.py` | `IMPORT_SORTING_ONLY` | `+29/-51` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `mlog/content_cache.py` | `IMPORT_SORTING_ONLY` | `+16/-46` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `mlog/content_dataflow.py` | `IMPORT_SORTING_ONLY` | `+8/-8` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `mlog/content_explain.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+10/-15` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `mlog/content_validator.py` | `IMPORT_SORTING_ONLY` | `+27/-54` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `mlog/decompiler/__init__.py` | `IMPORT_SORTING_ONLY` | `+29/-81` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `mlog/decompiler/__init__.pyi` | `IMPORT_SORTING_ONLY` | `+71/-94` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `mlog/decompiler/dataflow.py` | `IMPORT_SORTING_ONLY` | `+17/-38` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `mlog/decompiler/errors.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+1/-0` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `mlog/decompiler/expression.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+7/-8` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `mlog/decompiler/function_analyzer.py` | `IMPORT_SORTING_ONLY` | `+10/-15` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `mlog/decompiler/function_ir.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+5/-6` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `mlog/decompiler/naming.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+4/-15` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `mlog/decompiler/parser.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+2/-7` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `mlog/decompiler/semantics.py` | `IMPORT_SORTING_ONLY` | `+9/-21` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `mlog/decompiler/sourcemap.py` | `IMPORT_SORTING_ONLY` | `+12/-24` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `mlog/decompiler/structured_ir.py` | `IMPORT_SORTING_ONLY` | `+8/-12` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `mlog/decompiler/structurer.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+10/-34` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `mlog/emitter.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+0/-1` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `mlog/errors.py` | `IMPORT_SORTING_ONLY` | `+1/-1` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `mlog/extract_content.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+0/-1` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `mlog/ir.py` | `IMPORT_SORTING_ONLY` | `+1/-1` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `mlog/metadata.py` | `IMPORT_SORTING_ONLY` | `+13/-38` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `mlog/mindustry_discovery.py` | `MIXED_OR_UNCERTAIN` | `+17/-4` | AL/AM semantic edits + 1 external `isort` blank-line removal (L29) |
| `mlog/mindustry_validator.py` | `IMPORT_SORTING_ONLY` | `+4/-2` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `mlog/mlog_registry.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+10/-26` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `mlog/mlog_registry.pyi` | `GENERATED_STUB_CHANGE` | `+1/-0` | Regenerated to HEAD by `test_imports_and_stub.py` during AO1 |
| `mlog/optimizer.py` | `IMPORT_SORTING_ONLY` | `+1/-1` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `mlog/parser.py` | `IMPORT_SORTING_ONLY` | `+3/-2` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `run_tests.py` | `CODE_OR_SEMANTIC_CHANGE` | `+1/-0` | Intentional AL/AM change (not external) |
| `src/__init__.py` | `IMPORT_SORTING_ONLY` | `+1/-1` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `src/beta/__init__.pyi` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+2/-1` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `src/comments.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+0/-1` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `src/compiler.py` | `IMPORT_SORTING_ONLY` | `+16/-41` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `src/constants.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+0/-1` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `src/content/__init__.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+7/-27` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `src/content/__init__.pyi` | `GENERATED_STUB_CHANGE` | `+2/-1` | Regenerated to HEAD by `test_imports_and_stub.py` during AO1 |
| `src/content/registry.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+10/-48` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `src/content_analyzer.py` | `IMPORT_SORTING_ONLY` | `+29/-51` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `src/content_cache.py` | `IMPORT_SORTING_ONLY` | `+16/-46` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `src/content_dataflow.py` | `IMPORT_SORTING_ONLY` | `+8/-8` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `src/content_explain.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+10/-15` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `src/content_validator.py` | `IMPORT_SORTING_ONLY` | `+27/-54` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `src/decompiler/__init__.py` | `IMPORT_SORTING_ONLY` | `+29/-81` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `src/decompiler/__init__.pyi` | `IMPORT_SORTING_ONLY` | `+71/-94` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `src/decompiler/dataflow.py` | `IMPORT_SORTING_ONLY` | `+17/-38` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `src/decompiler/errors.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+1/-0` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `src/decompiler/expression.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+7/-8` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `src/decompiler/function_analyzer.py` | `IMPORT_SORTING_ONLY` | `+10/-15` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `src/decompiler/function_ir.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+5/-6` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `src/decompiler/naming.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+4/-15` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `src/decompiler/parser.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+2/-7` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `src/decompiler/semantics.py` | `IMPORT_SORTING_ONLY` | `+9/-21` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `src/decompiler/sourcemap.py` | `IMPORT_SORTING_ONLY` | `+12/-24` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `src/decompiler/structured_ir.py` | `IMPORT_SORTING_ONLY` | `+8/-12` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `src/decompiler/structurer.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+10/-34` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `src/emitter.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+0/-1` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `src/errors.py` | `IMPORT_SORTING_ONLY` | `+1/-1` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `src/extract_content.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+0/-1` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `src/ir.py` | `IMPORT_SORTING_ONLY` | `+1/-1` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `src/metadata.py` | `IMPORT_SORTING_ONLY` | `+13/-38` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `src/mindustry_discovery.py` | `MIXED_OR_UNCERTAIN` | `+17/-4` | AL/AM semantic edits + 1 external `isort` blank-line removal (L29) |
| `src/mindustry_validator.py` | `IMPORT_SORTING_ONLY` | `+4/-2` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `src/mlog.py` | `IMPORT_SORTING_ONLY` | `+93/-159` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `src/mlog.pyi` | `GENERATED_STUB_CHANGE` | `+52/-7` | Regenerated to HEAD by `test_imports_and_stub.py` during AO1 |
| `src/mlog_registry.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+10/-26` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `src/mlog_registry.pyi` | `GENERATED_STUB_CHANGE` | `+1/-0` | Regenerated to HEAD by `test_imports_and_stub.py` during AO1 |
| `src/optimizer.py` | `IMPORT_SORTING_ONLY` | `+1/-1` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `src/parser.py` | `IMPORT_SORTING_ONLY` | `+3/-2` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `tests/_mypy_helper.py` | `IMPORT_SORTING_ONLY` | `+1/-1` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `tests/content_verification_harness.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+8/-19` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `tests/corpus/compiler_generated/sensor_monitoring.py` | `IMPORT_SORTING_ONLY` | `+1/-1` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `tests/corpus/mindustry_api/sensor_control_full.py` | `IMPORT_SORTING_ONLY` | `+1/-1` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `tests/execution_trace_harness.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+2/-6` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `tests/optimizer_diff_harness.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+9/-16` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `tests/test_array.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+2/-1` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `tests/test_aug_assign.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+3/-5` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `tests/test_bitwise_support.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+3/-5` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `tests/test_block_array.py` | `IMPORT_SORTING_ONLY` | `+3/-2` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `tests/test_builtins_and_properties.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+5/-5` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `tests/test_cli_clipboard.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+3/-7` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `tests/test_cli_functions.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+0/-1` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `tests/test_comment_to_print.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+3/-5` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `tests/test_compiler_examples.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+0/-1` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `tests/test_constant_folding.py` | `IMPORT_SORTING_ONLY` | `+7/-15` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `tests/test_content_analyzer.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+3/-8` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `tests/test_content_api.py` | `IMPORT_SORTING_ONLY` | `+8/-33` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `tests/test_content_cache.py` | `IMPORT_SORTING_ONLY` | `+6/-13` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `tests/test_content_dataflow.py` | `IMPORT_SORTING_ONLY` | `+4/-9` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `tests/test_content_explain.py` | `IMPORT_SORTING_ONLY` | `+5/-14` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `tests/test_content_validator.py` | `IMPORT_SORTING_ONLY` | `+5/-11` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `tests/test_control_namespace.py` | `IMPORT_SORTING_ONLY` | `+1/-1` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `tests/test_corpus_hardening.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+0/-1` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `tests/test_cross_module_interprocedural.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+4/-13` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `tests/test_decompiler_control_flow_realworld.py` | `IMPORT_SORTING_ONLY` | `+1/-1` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `tests/test_decompiler_dest_var_recovery.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+2/-1` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `tests/test_decompiler_examples.py` | `IMPORT_SORTING_ONLY` | `+1/-1` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `tests/test_decompiler_full_coverage.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+1/-0` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `tests/test_decompiler_imports.py` | `IMPORT_SORTING_ONLY` | `+5/-7` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `tests/test_decompiler_loops.py` | `IMPORT_SORTING_ONLY` | `+1/-1` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `tests/test_decompiler_phase1.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+2/-8` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `tests/test_decompiler_phase2.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+4/-13` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `tests/test_decompiler_phase3.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+5/-15` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `tests/test_decompiler_phase4.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+3/-10` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `tests/test_decompiler_temporaries.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+2/-2` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `tests/test_decompiler_ucontrol_aliases.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+1/-0` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `tests/test_differential_and_metamorphic.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+5/-15` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `tests/test_draw_clear.py` | `IMPORT_SORTING_ONLY` | `+2/-1` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `tests/test_draw_namespace.py` | `IMPORT_SORTING_ONLY` | `+2/-1` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `tests/test_for_loop.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+3/-5` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `tests/test_fstring_formatting.py` | `IMPORT_SORTING_ONLY` | `+4/-2` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `tests/test_harness_classpath.py` | `CODE_OR_SEMANTIC_CHANGE` | `+164/-0` | Intentional AL/AM change (not external) |
| `tests/test_imports_and_stub.py` | `IMPORT_SORTING_ONLY` | `+5/-10` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `tests/test_int_enum.py` | `IMPORT_SORTING_ONLY` | `+1/-1` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `tests/test_interprocedural_dataflow.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+5/-15` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `tests/test_ir_optimizer.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+6/-11` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `tests/test_lattice_diagnostic_provenance.py` | `IMPORT_SORTING_ONLY` | `+12/-35` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `tests/test_local_array.py` | `IMPORT_SORTING_ONLY` | `+5/-4` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `tests/test_loop_jvm_differential.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+3/-6` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `tests/test_memory_bank_header_protocol.py` | `IMPORT_SORTING_ONLY` | `+3/-2` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `tests/test_milestone_a_jvm.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+3/-5` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `tests/test_milestone_b_jvm.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+3/-5` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `tests/test_milestone_c_jvm.py` | `IMPORT_SORTING_ONLY` | `+4/-6` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `tests/test_milestone_d_decompiler.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+5/-15` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `tests/test_milestone_d_jvm.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+3/-5` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `tests/test_milestone_e_decompiler.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+3/-10` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `tests/test_milestone_e_frontend_perf.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+2/-1` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `tests/test_milestone_e_jvm.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+3/-5` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `tests/test_milestone_f_decompiler.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+4/-15` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `tests/test_milestone_f_frontend_perf.py` | `IMPORT_SORTING_ONLY` | `+3/-2` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `tests/test_milestone_f_jvm.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+3/-5` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `tests/test_milestone_g_dsl_symbols.py` | `IMPORT_SORTING_ONLY` | `+4/-6` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `tests/test_milestone_g_jvm.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+3/-5` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `tests/test_milestone_h_jvm.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+3/-5` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `tests/test_milestone_h_sourcemap.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+2/-6` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `tests/test_milestone_i_jvm.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+3/-5` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `tests/test_milestone_i_lexical_scope.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+9/-8` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `tests/test_milestone_j_jvm.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+3/-5` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `tests/test_milestone_k_jvm.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+3/-5` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `tests/test_milestone_k_optimizer.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+3/-8` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `tests/test_milestone_l_jvm.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+3/-5` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `tests/test_milestone_l_scope.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+11/-15` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `tests/test_milestone_m_decompiler_fidelity.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+2/-2` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `tests/test_milestone_m_jvm.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+3/-6` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `tests/test_milestone_n_execution_fidelity.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+4/-8` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `tests/test_milestone_n_jvm.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+3/-6` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `tests/test_milestone_p_jvm.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+3/-6` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `tests/test_milestone_p_roundtrip_audit.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+5/-11` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `tests/test_milestone_r_jvm.py` | `IMPORT_SORTING_ONLY` | `+4/-6` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `tests/test_milestone_r_optimizer.py` | `IMPORT_SORTING_ONLY` | `+3/-8` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `tests/test_milestone_s_jvm.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+5/-6` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `tests/test_milestone_s_optimizer.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+6/-8` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `tests/test_milestone_t_perf.py` | `IMPORT_SORTING_ONLY` | `+7/-15` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `tests/test_milestone_u_compat.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+0/-1` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `tests/test_min_max_support.py` | `IMPORT_SORTING_ONLY` | `+2/-1` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `tests/test_noop.py` | `IMPORT_SORTING_ONLY` | `+3/-5` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `tests/test_op_namespace.py` | `IMPORT_SORTING_ONLY` | `+4/-3` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `tests/test_p1_ergonomics.py` | `IMPORT_SORTING_ONLY` | `+4/-2` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `tests/test_p2_ergonomics.py` | `IMPORT_SORTING_ONLY` | `+5/-2` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `tests/test_p3_ergonomics.py` | `IMPORT_SORTING_ONLY` | `+5/-14` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `tests/test_p4_remediation.py` | `IMPORT_SORTING_ONLY` | `+5/-7` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `tests/test_p5_remediation.py` | `IMPORT_SORTING_ONLY` | `+8/-8` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `tests/test_packaging_and_wheel.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+0/-1` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `tests/test_phase1a.py` | `IMPORT_SORTING_ONLY` | `+3/-2` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `tests/test_phase1b.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+1/-0` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `tests/test_phase1c.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+1/-0` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `tests/test_phase1d.py` | `IMPORT_SORTING_ONLY` | `+2/-1` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `tests/test_phase1e.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+1/-0` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `tests/test_phase1f.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+1/-0` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `tests/test_phase2_control_flow.py` | `IMPORT_SORTING_ONLY` | `+3/-1` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `tests/test_phase2_golden.py` | `IMPORT_SORTING_ONLY` | `+3/-1` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `tests/test_phase2_semantics.py` | `IMPORT_SORTING_ONLY` | `+3/-1` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `tests/test_print_buffer_semantics.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+14/-12` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `tests/test_project_analyzer.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+2/-7` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `tests/test_property_and_cache_verification.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+5/-15` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `tests/test_public_api_contracts.py` | `IMPORT_SORTING_ONLY` | `+1/-1` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `tests/test_registry.py` | `IMPORT_SORTING_ONLY` | `+7/-18` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `tests/test_select_and_ternary.py` | `IMPORT_SORTING_ONLY` | `+1/-1` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `tests/test_semantic_argument_recovery.py` | `IMPORT_SORTING_ONLY` | `+7/-12` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `tests/test_source_mapping.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+4/-10` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `tests/test_tier4_audio_markers_and_final.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+1/-0` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `tests/test_tier4_combat_spawning.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+2/-5` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `tests/test_tier4_messaging_and_cutscene.py` | `IMPORT_SORTING_ONLY` | `+6/-7` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `tests/test_tier4_rules_and_queries.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+3/-7` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `tests/test_tier4_weather_and_effects.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+2/-7` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `tests/test_tier4_world_state.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+5/-7` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `tests/test_unified_array.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+2/-1` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `tests/test_unit_namespace.py` | `IMPORT_SORTING_ONLY` | `+3/-2` | External `isort` reorder/regroup (AST-equivalent within import runs) |
| `tests/test_vars_api.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+5/-6` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `tools/benchmark_compiler.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+8/-14` | External `isort` wrapping/blank-line only (exact AST-equivalent) |
| `tools/build_harness.py` | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `+2/-4` | External `isort` wrapping/blank-line only (exact AST-equivalent) |

---

## 11. Final Verdict

### Verdict: **`FORMATTING CHANGES REQUIRE USER DECISION`**

All 210 purely external `.py`/`.pyi` modifications were verified to be default-`isort` import formatting/reordering/wrapping edits with **zero** semantic, comment, directive, or type-annotation changes. However, because they were unconfigured, conflicted with all 7 generated `.pyi` stubs (`python -m mlog.metadata`), increased Ruff `E402` (`65 → 177`) and net `I001` (`148 → 151` files), and mixed a 1-line blank removal into both `mindustry_discovery.py` mirrors, explicit user approval is required before reverting or separating them in AO2.
