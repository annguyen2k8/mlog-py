# Milestone AO3 — Controlled Ruff Regression Recovery Plan

- **Date**: 2026-12-24
- **Repository**: `/data/data/com.termux/files/home/mlog-project/mlog-py`
- **Branch / HEAD / Upstream**: `main` (`origin/main`) at `139557110b96a002f765162768c19963ac8ad685` (tag `v0.10.0`)
- **Mode**: **Read-only planning — NO recovery mutations performed**
- **Prior Audits**: [`docs/MILESTONE_AO1_WORKTREE_AUDIT.md`](MILESTONE_AO1_WORKTREE_AUDIT.md) | [`docs/MILESTONE_AO2_POST_RUFF_AUDIT.md`](MILESTONE_AO2_POST_RUFF_AUDIT.md)
- **Status**: **`AWAITING EXPLICIT USER APPROVAL`** (Phase 2 complete; Phase 3 gate active)

---

## 1. Executive Summary & Attribution Accounting

Every single working-tree entry (**239** modified tracked files + **9** untracked files = **248** `git status --short` entries; **0** staged) has been forensically attributed against `HEAD`, filesystem timestamps (`+0700`), AO1 preflight inventory (`214` `.py`/`.pyi` files), and AO2 post-Ruff diagnostics.

**Key invariants verified without mutating repository state:**

1. `AGENTS.md` is unmodified (`git diff -- AGENTS.md` empty). `../Mindustry` is untouched (`git -C ../Mindustry status --short` empty). Staged file count is **`0`**.
2. All **7 generated `.pyi` stubs** were verified **in-memory** (zero disk writes) against `mlog.metadata.generate_pyi()`, `generate_content_pyi()`, and `generate_registry_pyi()`: all three canonical outputs match **`HEAD` byte-for-byte**.
3. `mlog/mlog_registry_data.py` and `src/mlog_registry_data.py` are **clean** (unmodified vs `HEAD`). `mlog/content/data.py` and `src/content/data.py` were modified **only** at `22:39` by Ruff (`RUFF_2239_ONLY`).
4. Mirror parity across `mlog/` ↔ `src/` (`50` shared files) currently shows **`48` byte-identical** and **`2` expected entry-point diffs** (`__init__.py` vs `mlog.py`), while the logical mirror pair **`mlog/__init__.py` ↔ `src/mlog.py`** (byte-identical `fd4b8925ce47d32a` at `HEAD`) has diverged (`7fbfdaf02b29b36a` vs `d72c147140f519d7`, **`174` unified diff lines**, `1` hunk, **`4,190` bytes stripped** from `src/mlog.py`).
5. **19** files previously modified by the `19:44` `isort` run were rewritten back to **byte-identical `HEAD`** by the `22:39` Ruff run and no longer appear in `git diff`.

### Master File & Hunk Attribution Table (239 Modified Tracked Files)

> `-U0` counts isolate individual contiguous changed-line blocks; `-U3` counts match standard `git diff` hunks. `git diff --shortstat` confirms **`239 files changed, 6772 insertions(+), 7116 deletions(-)`**.

| Group | Classification | Files | `-U0` Hunks | `-U3` Hunks | `+/-` Lines | Timestamps (`+0700`) | Proposed Recovery Disposition |
| --- | --- | ---: | ---: | ---: | ---: | --- | --- |
| **G1** | Baseline / AL & AM legitimate changes | **2** | 8 | 6 | `+192/-3` | `18:02`, `18:51` | **PRESERVE** (untouched) |
| **G2** | Baseline / AN legitimate CI & ADR-006 changes | **2** | 2 | 2 | `+178/-0` | `19:44:13`, `19:45:18` | **PRESERVE** (untouched) |
| **G3** | Baseline / AO1–AO2 handoff docs | **2** | 11 | 2 | `+57/-111` | `23:04:26`, `23:09:42` | **PRESERVE** (untouched) |
| **G4** | Generated `.pyi` stub drift (`22:39` Ruff; prior `19:44` `isort` already reset in AO1) | **7** | 528 | 164 | `+588/-658` | `22:39` | **RESTORE** from `HEAD` (Scope A — verified == generator) |
| **G5** | Pure `22:39` Ruff changes (clean at `HEAD` in AO1) | **39** | 386 | 248 | `+456/-485` | `22:39` | **RESTORE** from `HEAD` (Scope A) |
| **G6** | Mixed `19:44` `isort` + `22:39` Ruff (no AL/AM code) | **160** | 3,315 | 1,926 | `+5,131/-5,707` | `22:39` (overwrote `19:44`) | **RESTORE** from `HEAD` (Scope A+C — see §3) |
| **G7** | Mixed AL/AM + `19:44` `isort` + `22:39` Ruff | **3** | 84 | 54 | `+144/-118` | `22:39` (overwrote `19:44`) | **SELECTIVE HUNK RESTORE** (preserve AL/AM; see §4) |
| **G8** | Pure `19:44` `isort` changes (untouched by `22:39` Ruff) | **24** | 33 | 26 | `+26/-34` | `19:44` | **SEPARATE DECISION** (Scope B — see §5) |
| **Total** | | **239** | **4,367** | **2,428** | **`+6,772/-7,116`** | | |

### Untracked Files (9 Entries — All Preserved Unless Proven Ruff-Generated)

| Path | Mtime (`+0700`) | Attribution | Disposition |
| --- | --- | --- | --- |
| `.github/workflows/mindustry-v160-9.yml` | `2026-12-24 19:44:13` | AN legitimate workflow | **PRESERVE** |
| `docs/MILESTONE_AK_MINDUSTRY_160_9_COMPATIBILITY.md` | `2026-12-24 17:56:49` | AK audit report | **PRESERVE** |
| `docs/MILESTONE_AL_MINDUSTRY_160_9_VERIFICATION.md` | `2026-12-24 18:23:56` | AL verification report | **PRESERVE** |
| `docs/MILESTONE_AM_BASELINE_POLICY.md` | `2026-12-24 18:54:59` | AM policy report | **PRESERVE** |
| `docs/MILESTONE_AN_CI_IMPLEMENTATION.md` | `2026-12-24 19:47:16` | AN implementation report | **PRESERVE** |
| `docs/MILESTONE_AO1_WORKTREE_AUDIT.md` | `2026-12-24 22:33:25` | AO1 audit report | **PRESERVE** |
| `docs/MILESTONE_AO2_POST_RUFF_AUDIT.md` | `2026-12-24 23:09:42` | AO2 audit report | **PRESERVE** |
| `docs/adr/0006-mindustry-baseline-policy.md` | `2026-12-24 19:45:18` | AN ADR-006 | **PRESERVE** |
| `tests/test_milestone_al_jvm.py` | `2026-12-24 22:39:47` | **Mixed / Uncertain** (created in AL; AO1 noted `19:44` mtime; AO2 noted `22:39:47` mtime — no `git HEAD` baseline) | **PRESERVE UNTOUCHED** (unresolved import-formatting hunk; do not delete or auto-edit) |

---

## 2. Confirmed AO2 Regressions Mapped to Exact Hunks

| AO2 # | Severity | File(s) & Exact Hunk(s) | Ruff Rule | Impact | Group / Scope |
| :---: | --- | --- | --- | --- | --- |
| 1 | **CRITICAL** | `mlog/content_cache.py:27,1522` & `src/content_cache.py:27,1522` (`+from typing_extensions import Self`, `-> Self`) | `PYI034` | Breaks zero-dependency runtime (3 packaging tests fail with `ModuleNotFoundError`) | **G6** / Scope A+C |
| 2a | **HIGH** | `mlog/content_dataflow.py:263` & `src/content_dataflow.py:263` (`ContentInferenceRecord.provenance = _LazyProvenanceDescr()`) | `B010` | `mypy [assignment]` error | **G6** / Scope A+C |
| 2b | **HIGH** | `mlog/content_dataflow.py:1627,2448` & `src/content_dataflow.py:1627,2448` (`ast.ExceptHandler and .name or isinstance(..., FunctionDef/AsyncFunctionDef/ClassDef)`) | `SIM114` | `mypy [arg-type]` errors (`str \| None` passed to `set.add(str)`) | **G6** / Scope A+C |
| 2c | **HIGH** | `mlog/content_validator.py:865` & `src/content_validator.py:865` (`ast.Return and .value is not None or isinstance(stmt, ast.Expr)`) | `SIM114` | `mypy [arg-type]` error (`expr \| None` passed to `_scan_expr(AST)`) | **G6** / Scope A+C |
| 3 | **HIGH** | `mlog/__init__.py` (`7fbfdaf02b29b36a`, 36,297 B) vs `src/mlog.py` (`d72c147140f519d7`, 32,107 B) — `174` unified-diff lines, `4,190` B stripped | `F401` + `PLE0605` | Breaks byte-identical mirror invariant (`HEAD`: `fd4b8925ce47d32a` == `fd4b8925ce47d32a`; 3 mirror tests fail) | **G6** / Scope A+C |
| 4 | **MEDIUM** | All 7 generated `.pyi` stubs (`mlog.pyi`, `src/mlog.pyi`, `mlog/__init__.pyi`, `mlog/content/__init__.pyi`, `src/content/__init__.pyi`, `mlog/mlog_registry.pyi`, `src/mlog_registry.pyi`) | `UP006`/`UP007`/`UP045`/`I001`/`PYI*` | Drops `BuiltinVarToken.__repr__`/`__str__`, alters typing syntax & import order (1 compat test fails) | **G4** / Scope A |

Additional verified low-severity Ruff-only damage removed under Scope A+C:
- `mlog/decompiler/structurer.py` (+ `src/` mirror): `F841` left dangling `self.block_by_address.get(curr_addr)`.
- `tests/test_tier4_messaging_and_cutscene.py`: `F841` left dangling `[l.strip() for l in ...]`.
- `mlog/content/__init__.py` (+ `src/` mirror): `RUF022` introduced malformed 21-space indentation in `__all__`.
- `mlog/decompiler/__init__.py` (+ `src/` mirror): `RUF022` misplaced `# Phase 2`/`3`/`4`/`Semantics` comments above wrong exports.
- `examples/decompiler/roundtrip_verify.py`: `F841` deleted `all_passed = True`.
- `mlog/content_cache.py` (+ `src/` mirror): `RUF023` reordered `_LazyStepTable.__slots__`.
- `tests/test_cross_module_interprocedural.py`, `tests/test_interprocedural_dataflow.py`, `tests/test_lattice_diagnostic_provenance.py`, `tests/test_select_and_ternary.py`: `RUF015` changed `IndexError` → `StopIteration` on empty sequences.
- `mlog/content/data.py` & `src/content/data.py` (**G5**): generated data files carrying `Do not hand-edit this file.` rewritten by Ruff `UP006`.

---

## 3. Separating `19:44` `isort` From `22:39` Ruff

The two external formatter runs **cannot** be treated as a single unexplained revert:

1. **`22:39` Ruff ONLY (`G4`: 7 files + `G5`: 39 files + non-import hunks in `G6`/`G7`):**
   - **G4** (7 generated `.pyi` stubs) were already reset to `HEAD` during AO1 when `test_imports_and_stub.py` ran `python -m mlog.metadata`. Every byte of their current diff (`528` `-U0` hunks) is **100% `22:39` Ruff**.
   - **G5** (39 files, `386` `-U0` hunks) were completely **clean at `HEAD`** in AO1 (not modified by `19:44` `isort`). Every hunk is **100% `22:39` Ruff**.
   - Within **G6** (`160` files, `3,315` `-U0` hunks): `44` `future_annotations` hunks (`from __future__ import annotations`), `2,779` `body_or_other` hunks (typing syntax, `SIM*`, `B010`, `RUF*`, `F841`, etc.), and `145` continuation hunks are **100% `22:39` Ruff**. Only the `314` `import_like` and `33` `blank_only` hunks overlap the earlier `19:44` `isort` run.
   - Within **G7** (`run_tests.py`, `mlog/mindustry_discovery.py`, `src/mindustry_discovery.py`): **exact** hunk-by-hunk separation is given in §4 below.
2. **`19:44` `isort` ONLY (`G8`: 24 files, `33` `-U0` hunks, `26` `-U3` hunks + `HEAD` L29 blank-line deletion in both `mindustry_discovery.py` mirrors):**
   - Untouched since `2026-12-24 19:44`. Strictly import sorting/wrapping/blank-line changes (`24` `import_like`, `9` `blank_only`). Zero body or typing changes. Zero AL/AM changes.
   - Note: `src/__init__.py` is in **G8** — it is the compatibility shim redirecting `src.mlog` to `mlog/__init__.py` (NOT a mirror of `mlog/__init__.py`; `mlog/__init__.py` mirrors `src/mlog.py`, which is in **G6**).
3. **Overlap Limitation (No `19:44` Git Snapshot):**
   - Because the `19:44` `isort` edits were **never committed**, Git holds no intermediate `19:44` tree object. For **G6** (`160` files), restoring to `HEAD` reverts both the `22:39` Ruff edits and the underlying `19:44` `isort` import-block edits (Scope A+C). Leaving G6 import blocks in their post-Ruff state while reverting body hunks would leave unconfigured Ruff `I001` churn and fail `isort --check-only .` and mirror checks (`src/mlog.py`).
4. **19 AO1 Files Already Reset to `HEAD` by Ruff (No Action Needed):**
   - `examples/compiler/content_aware_dsl.py`, `examples/cross_module_interprocedural_analysis.py`, `examples/explainable_analysis.py`, `examples/incremental_analysis.py`, `examples/interprocedural_content_analysis.py`, `tests/test_array.py`, `tests/test_for_loop.py`, `tests/test_milestone_a_jvm.py`, `tests/test_milestone_b_jvm.py`, `tests/test_milestone_e_frontend_perf.py`, `tests/test_milestone_e_jvm.py`, `tests/test_milestone_g_jvm.py`, `tests/test_milestone_h_jvm.py`, `tests/test_milestone_h_sourcemap.py`, `tests/test_milestone_i_jvm.py`, `tests/test_milestone_j_jvm.py`, `tests/test_milestone_l_jvm.py`, `tests/test_milestone_s_jvm.py`, `tests/test_milestone_s_optimizer.py`.

---

## 4. Hunk-by-Hunk Plan for Mixed AL/AM Files (G7 — 3 Files, 84 `-U0` Hunks)

> **NEVER run whole-file restore on any G7 file.** Preserve AL and AM hunks verbatim via targeted hunk-level patching (`git apply` with a constructed minimal reverse patch or explicit targeted edit verified against `HEAD` + AL/AM diff).

### 4.1 `run_tests.py` (2 `-U0` hunks; AL + Ruff)

| Hunk (`-U0`) | Lines | Current State | Intended State | Source | Evidence | Disposition |
| --- | --- | --- | --- | --- | --- | --- |
| #1 | `@@ -60,0 +61 @@` | `"test_milestone_al_jvm",` added to `JVM_TEST_MODULES` | Keep `"test_milestone_al_jvm",` | **AL** | Matches AL report & untracked `tests/test_milestone_al_jvm.py`; AO1 `CODE_OR_SEMANTIC_CHANGE` | **PRESERVE** |
| #2 | `@@ -70,2 +71 @@` | `mod = mod.removeprefix("tests.")` | `if mod.startswith("tests."):` / `mod = mod[len("tests."):]` | **Ruff `22:39`** (`FURB188`) | Absent in AO1 (`+1/-0` only); mtime `22:39`; pure `FURB188` rewrite | **RESTORE** (Scope A) |

### 4.2 `mlog/mindustry_discovery.py` (41 `-U0` hunks; AL + AM + `19:44` `isort` + `22:39` Ruff)

| Hunk(s) (`-U0`) | Lines | Current State | Intended State | Source | Evidence | Disposition |
| --- | --- | --- | --- | --- | --- | --- |
| #1 | `@@ -24,0 +25 @@` | `+from collections.abc import Iterable, Sequence` | Remove line | **Ruff `22:39`** (`UP035`/`I001`) | Absent in AO1 (`HEAD` had `typing.Iterable`/`Sequence`) | **RESTORE** (Scope A) |
| #2 (line 27) | `@@ -27,2 +27,0 @@` | `from typing import Dict, Iterable, List, Optional, Sequence, Tuple` deleted | Restore `from typing import Dict, Iterable, List, Optional, Sequence, Tuple` | **Ruff `22:39`** (`UP035`/`F401`) | Required after restoring `Dict`/`List`/`Optional`/`Tuple` annotations | **RESTORE** (Scope A) |
| #2 (blank line) | `@@ -27,2 +27,0 @@` | 1 blank line deleted before `_REPO_ROOT` (`HEAD` had 2 blank lines: L28 & L29) | Restore 2nd blank line (Scope B) or leave 1 blank line (Option 2) | **`19:44` `isort`** | AO1 §3 explicitly isolated 1 blank-line deletion at L29 | **SEPARATE** (Scope B — recommend restore to match `HEAD`) |
| #3 | `@@ -86,0 +86,2 @@` | `UnitAssembler.class` & `UnitAssembler$UnitAssemblerBuild.class` added to `_CORE_REQUIRED_CLASSES` | Keep both lines | **AL** | Matches AL report & `MindustryHarness.java` | **PRESERVE** |
| #4–#23, #26–#41 (36 hunks) | L125–L719 | `Optional[X]`→`X \| None`, `List[X]`→`list[X]`, `Dict`→`dict`, `Tuple`→`tuple` | Restore `Optional`/`List`/`Dict`/`Tuple` annotations matching `HEAD` | **Ruff `22:39`** (`UP006`/`UP007`/`UP045`) | Absent in AO1; mtime `22:39`; pure annotation rewrites | **RESTORE** (Scope A) |
| #24–#25 | `@@ -423,0 +425,11 @@`, `@@ -425,3 +437,4 @@` | `_looks_like_arc_checkout()` docstring + `settings.gradle`/`arc-core` source/build markers | Keep docstring & logic verbatim | **AM** | Matches AM report & `tests/test_harness_classpath.py` (4 regression tests) | **PRESERVE** |

### 4.3 `src/mindustry_discovery.py` (41 `-U0` hunks; byte-identical mirror of `mlog/mindustry_discovery.py`)

Identical hunk numbers, line ranges, sources, and dispositions as §4.2. Post-recovery invariant: `diff -u mlog/mindustry_discovery.py src/mindustry_discovery.py` must return exit **`0`** (byte-identical).

---

## 5. Canonical Verification for Generated `.pyi` Stubs (G4 — 7 Files, No Generator Executed)

Without running `python -m mlog.metadata` on disk, all three generator functions were imported read-only and evaluated in-memory:

| File Path | Current SHA-256 (16) | `HEAD` SHA-256 (16) | In-Memory Generator Function & SHA-256 (16) | `HEAD == Generator` | `-U0` / `-U3` | `+/-` | Recovery Method |
| --- | --- | --- | --- | :---: | :---: | :---: | --- |
| `mlog.pyi` | `435dd7f1a37c9d76` | `6840f6dd0565f3ba` | `generate_pyi()` → `6840f6dd0565f3ba` | **YES** | `156` / `42` | `+142/-168` | `git restore --source=HEAD -- mlog.pyi` (Scope A) |
| `src/mlog.pyi` | `435dd7f1a37c9d76` | `6840f6dd0565f3ba` | `generate_pyi()` → `6840f6dd0565f3ba` | **YES** | `156` / `42` | `+142/-168` | `git restore --source=HEAD -- src/mlog.pyi` (Scope A) |
| `mlog/__init__.pyi` | `435dd7f1a37c9d76` | `6840f6dd0565f3ba` | `generate_pyi()` → `6840f6dd0565f3ba` | **YES** | `156` / `42` | `+142/-168` | `git restore --source=HEAD -- mlog/__init__.pyi` (Scope A) |
| `mlog/content/__init__.pyi` | `5ebfb2a1d08b0b6e` | `46c8add4a415bcdc` | `generate_content_pyi()` → `46c8add4a415bcdc` | **YES** | `21` / `13` | `+65/-60` | `git restore --source=HEAD -- mlog/content/__init__.pyi` (Scope A) |
| `src/content/__init__.pyi` | `5ebfb2a1d08b0b6e` | `46c8add4a415bcdc` | `generate_content_pyi()` → `46c8add4a415bcdc` | **YES** | `21` / `13` | `+65/-60` | `git restore --source=HEAD -- src/content/__init__.pyi` (Scope A) |
| `mlog/mlog_registry.pyi` | `fddf56b67eeebb64` | `97a8471b310c03c8` | `generate_registry_pyi()` → `97a8471b310c03c8` | **YES** | `9` / `6` | `+16/-17` | `git restore --source=HEAD -- mlog/mlog_registry.pyi` (Scope A) |
| `src/mlog_registry.pyi` | `fddf56b67eeebb64` | `97a8471b310c03c8` | `generate_registry_pyi()` → `97a8471b310c03c8` | **YES** | `9` / `6` | `+16/-17` | `git restore --source=HEAD -- src/mlog_registry.pyi` (Scope A) |

> Note: Non-generated `.pyi` files (`mlog/beta/__init__.pyi`, `src/beta/__init__.pyi`, `mlog/decompiler/__init__.pyi`, `src/decompiler/__init__.pyi`) belong to **G6** (not G4) and also have `HEAD` as their verified canonical pre-formatter state.

---

## 6. Recovery Options for User Approval

| Option | Scope Restored | Scope Preserved | Pros / Cons | Recommendation |
| --- | --- | --- | --- | --- |
| **Option 1** | **Scope A** (G4 + G5 + G7 Ruff hunks) + **Scope C** (G6) + **Scope B** (G8 + G7 `isort` blank line) | **G1** (AL/AM), **G2** (AN), **G3** (AO2 handoff), **G7 AL/AM hunks**, **all 9 untracked files** (incl. `test_milestone_al_jvm.py`) | Eliminates all 4 AO2 regressions, all dangling `F841`/`RUF022`/`RUF015` changes, and all unconfigured `isort`/`Ruff` churn; leaves a 100% clean AK–AN working tree ready for the 4-commit plan | **RECOMMENDED** |
| **Option 2** | **Scope A** (G4 + G5 + G7 Ruff hunks) + **Scope C** (G6) **only** | Same as Option 1 + **G8** (24 `19:44` `isort`-only files) + L29 blank line in G7 | Eliminates all `22:39` Ruff regressions, **but** leaves `19:44` `isort` edits in 24 files while removing `19:44` `isort` edits in the 160 G6 files (inconsistent; `isort --check-only .` still fails on `146+` files) | Acceptable only if explicitly requested |
| **Option 3** | Minimal AO2-failing files only (`content_cache.py`, `content_dataflow.py`, `content_validator.py`, `mlog/__init__.py`, `src/mlog.py`, 7 generated stubs) | Everything else left post-Ruff | Fixes 9 test failures, **but** leaves `190+` files of `--unsafe-fixes` churn (dangling `F841`, corrupted `__all__` indentation, misplaced `# Phase` comments, `RUF015` exception changes) | **NOT RECOMMENDED** |

**Explicit Recovery Execution Sequence (Option 1 — ONLY after approval):**
1. Verify clean precondition (`git diff --cached` empty, `AGENTS.md` clean, no unexpected changes).
2. **Scope A — G4 (7 files):** `git restore --source=HEAD -- <7 explicit stub paths>`.
3. **Scope A — G5 (39 files):** `git restore --source=HEAD -- <39 explicit RUFF_2239_ONLY paths>`.
4. **Scope A+C — G6 (160 files):** `git restore --source=HEAD -- <160 explicit BOTH paths>`.
5. **Scope A (+ Scope B for L29) — G7 (3 files):** Apply verified hunk-level patch restoring only Ruff (+ optional L29 `isort`) hunks in `run_tests.py`, `mlog/mindustry_discovery.py`, and `src/mindustry_discovery.py`, preserving all AL/AM hunks verbatim.
6. **Scope B (separate step, if Option 1 approved) — G8 (24 files):** `git restore --source=HEAD -- <24 explicit ISORT_1944_ONLY paths>`.
7. Reinspect `git diff` of `G7`, run Phase 5 validation suite (`git diff --check`, Ruff read-only, `isort --check-only .`, Python 3.9 compat, clean-venv zero-dep test, `mypy`, mirror parity, stub consistency, focused compiler/optimizer tests, `python run_tests.py --all`).

> **No blanket `git checkout .`, `git restore .`, `git reset --hard`, or `git clean` will ever be used.**

---

## 7. Complete File-by-File Inventory (All 239 Modified Tracked Files)

### 7.1 Preserved Baseline & Milestone Files — G1 (`2`), G2 (`2`), G3 (`2`) = 6 Files

| File Path | Group | Mtime | Current Diff (`-U0`/`-U3`, `+/-`) | AL/AM Coexist? | Source | Method |
| --- | --- | --- | :---: | :---: | --- | --- |
| `tests/test_harness_classpath.py` | G1 | `2026-12-24 18:51:37` | `1/1` (`+164/-0`) | YES (entire file) | AL / AM legitimate | **PRESERVE** |
| `tools/harness/MindustryHarness.java` | G1 | `2026-12-24 18:02:44` | `7/5` (`+28/-3`) | YES (entire file) | AL / AM legitimate | **PRESERVE** |
| `.github/workflows/ci.yml` | G2 | `2026-12-24 19:44:13` | `1/1` (`+177/-0`) | No | AN legitimate | **PRESERVE** |
| `docs/adr/README.md` | G2 | `2026-12-24 19:45:18` | `1/1` (`+1/-0`) | No | AN legitimate | **PRESERVE** |
| `.agents/memory/handoff.md` | G3 | `2026-12-24 23:04:26` | `5/1` (`+30/-25`) | No | AO1–AO2 handoff | **PRESERVE** |
| `docs/HANDOFF.md` | G3 | `2026-12-24 23:09:42` | `6/1` (`+27/-86`) | No | AO1–AO2 handoff | **PRESERVE** |

### 7.2 Generated `.pyi` Stub Drift — G4 (`7` Files, Scope A)

| File Path | Current State | Intended State | Source Removed | Ruff Evidence | AL/AM? | Recovery Method |
| --- | --- | --- | --- | --- | :---: | --- |
| `mlog.pyi` | `sha256:435dd7f1a37c9d76` (`156` U0, `+142/-168`) | `HEAD` `sha256:6840f6dd0565f3ba` (== `generate_pyi()`) | `22:39` Ruff (`UP*`/`I001`/`PYI*`) | Reset to `HEAD` in AO1; rewritten at `22:39` | No | `git restore --source=HEAD -- mlog.pyi` |
| `mlog/__init__.pyi` | `sha256:435dd7f1a37c9d76` (`156` U0, `+142/-168`) | `HEAD` `sha256:6840f6dd0565f3ba` (== `generate_pyi()`) | `22:39` Ruff (`UP*`/`I001`/`PYI*`) | Reset to `HEAD` in AO1; rewritten at `22:39` | No | `git restore --source=HEAD -- mlog/__init__.pyi` |
| `mlog/content/__init__.pyi` | `sha256:5ebfb2a1d08b0b6e` (`21` U0, `+65/-60`) | `HEAD` `sha256:46c8add4a415bcdc` (== `generate_content_pyi()`) | `22:39` Ruff (`UP*`/`I001`/`PYI*`) | Reset to `HEAD` in AO1; rewritten at `22:39` | No | `git restore --source=HEAD -- mlog/content/__init__.pyi` |
| `mlog/mlog_registry.pyi` | `sha256:fddf56b67eeebb64` (`9` U0, `+16/-17`) | `HEAD` `sha256:97a8471b310c03c8` (== `generate_registry_pyi()`) | `22:39` Ruff (`UP*`/`I001`/`PYI*`) | Reset to `HEAD` in AO1; rewritten at `22:39` | No | `git restore --source=HEAD -- mlog/mlog_registry.pyi` |
| `src/content/__init__.pyi` | `sha256:5ebfb2a1d08b0b6e` (`21` U0, `+65/-60`) | `HEAD` `sha256:46c8add4a415bcdc` (== `generate_content_pyi()`) | `22:39` Ruff (`UP*`/`I001`/`PYI*`) | Reset to `HEAD` in AO1; rewritten at `22:39` | No | `git restore --source=HEAD -- src/content/__init__.pyi` |
| `src/mlog.pyi` | `sha256:435dd7f1a37c9d76` (`156` U0, `+142/-168`) | `HEAD` `sha256:6840f6dd0565f3ba` (== `generate_pyi()`) | `22:39` Ruff (`UP*`/`I001`/`PYI*`) | Reset to `HEAD` in AO1; rewritten at `22:39` | No | `git restore --source=HEAD -- src/mlog.pyi` |
| `src/mlog_registry.pyi` | `sha256:fddf56b67eeebb64` (`9` U0, `+16/-17`) | `HEAD` `sha256:97a8471b310c03c8` (== `generate_registry_pyi()`) | `22:39` Ruff (`UP*`/`I001`/`PYI*`) | Reset to `HEAD` in AO1; rewritten at `22:39` | No | `git restore --source=HEAD -- src/mlog_registry.pyi` |

### 7.3 Pure `22:39` Ruff Files — G5 (`39` Files, Scope A)

| File Path | Current State (`-U0`/`-U3`, `+/-`) | Intended State | Source Removed | Ruff Evidence | AL/AM? | Recovery Method |
| --- | :---: | --- | --- | --- | :---: | --- |
| `examples/compiler/beta_block_array.py` | `1/1` (`+1/-1`) | `HEAD` (`1395571`) | `22:39` Ruff only | Clean in AO1; mtime `2026-12-24 22:39:47` | No | `git restore --source=HEAD -- examples/compiler/beta_block_array.py` |
| `examples/compiler/beta_local_array.py` | `1/1` (`+1/-1`) | `HEAD` (`1395571`) | `22:39` Ruff only | Clean in AO1; mtime `2026-12-24 22:39:47` | No | `git restore --source=HEAD -- examples/compiler/beta_local_array.py` |
| `examples/decompiler/roundtrip_verify.py` | `1/1` (`+0/-1`) | `HEAD` (`1395571`) | `22:39` Ruff only | Clean in AO1; mtime `2026-12-24 22:39:47` | No | `git restore --source=HEAD -- examples/decompiler/roundtrip_verify.py` |
| `mlog/allocator.py` | `12/8` (`+13/-12`) | `HEAD` (`1395571`) | `22:39` Ruff only | Clean in AO1; mtime `2026-12-24 22:39:47` | No | `git restore --source=HEAD -- mlog/allocator.py` |
| `mlog/beta/__init__.py` | `9/8` (`+11/-9`) | `HEAD` (`1395571`) | `22:39` Ruff only | Clean in AO1; mtime `2026-12-24 22:39:47` | No | `git restore --source=HEAD -- mlog/beta/__init__.py` |
| `mlog/clipboard.py` | `8/5` (`+16/-15`) | `HEAD` (`1395571`) | `22:39` Ruff only | Clean in AO1; mtime `2026-12-24 22:39:47` | No | `git restore --source=HEAD -- mlog/clipboard.py` |
| `mlog/content/data.py` | `14/1` (`+14/-14`) | `HEAD` (`1395571`) | `22:39` Ruff only | Clean in AO1; mtime `2026-12-24 22:39:48` | No | `git restore --source=HEAD -- mlog/content/data.py` |
| `mlog/content/models.py` | `10/8` (`+12/-13`) | `HEAD` (`1395571`) | `22:39` Ruff only | Clean in AO1; mtime `2026-12-24 22:39:48` | No | `git restore --source=HEAD -- mlog/content/models.py` |
| `mlog/decompiler/cfg.py` | `31/13` (`+44/-44`) | `HEAD` (`1395571`) | `22:39` Ruff only | Clean in AO1; mtime `2026-12-24 22:39:50` | No | `git restore --source=HEAD -- mlog/decompiler/cfg.py` |
| `mlog/decompiler/content_resolver.py` | `15/10` (`+16/-16`) | `HEAD` (`1395571`) | `22:39` Ruff only | Clean in AO1; mtime `2026-12-24 22:39:50` | No | `git restore --source=HEAD -- mlog/decompiler/content_resolver.py` |
| `mlog/decompiler/dsl_symbols.py` | `26/17` (`+37/-35`) | `HEAD` (`1395571`) | `22:39` Ruff only | Clean in AO1; mtime `2026-12-24 22:39:50` | No | `git restore --source=HEAD -- mlog/decompiler/dsl_symbols.py` |
| `mlog/decompiler/instruction.py` | `8/6` (`+7/-9`) | `HEAD` (`1395571`) | `22:39` Ruff only | Clean in AO1; mtime `2026-12-24 22:39:50` | No | `git restore --source=HEAD -- mlog/decompiler/instruction.py` |
| `mlog/extract_registry.py` | `18/14` (`+17/-18`) | `HEAD` (`1395571`) | `22:39` Ruff only | Clean in AO1; mtime `2026-12-24 22:39:50` | No | `git restore --source=HEAD -- mlog/extract_registry.py` |
| `mlog/mlog.py` | `1/1` (`+0/-1`) | `HEAD` (`1395571`) | `22:39` Ruff only | Clean in AO1; mtime `2026-12-24 22:39:50` | No | `git restore --source=HEAD -- mlog/mlog.py` |
| `mlog/validator.py` | `8/6` (`+9/-8`) | `HEAD` (`1395571`) | `22:39` Ruff only | Clean in AO1; mtime `2026-12-24 22:39:50` | No | `git restore --source=HEAD -- mlog/validator.py` |
| `src/allocator.py` | `12/8` (`+13/-12`) | `HEAD` (`1395571`) | `22:39` Ruff only | Clean in AO1; mtime `2026-12-24 22:39:50` | No | `git restore --source=HEAD -- src/allocator.py` |
| `src/beta/__init__.py` | `9/8` (`+11/-9`) | `HEAD` (`1395571`) | `22:39` Ruff only | Clean in AO1; mtime `2026-12-24 22:39:50` | No | `git restore --source=HEAD -- src/beta/__init__.py` |
| `src/clipboard.py` | `8/5` (`+16/-15`) | `HEAD` (`1395571`) | `22:39` Ruff only | Clean in AO1; mtime `2026-12-24 22:39:50` | No | `git restore --source=HEAD -- src/clipboard.py` |
| `src/content/data.py` | `14/1` (`+14/-14`) | `HEAD` (`1395571`) | `22:39` Ruff only | Clean in AO1; mtime `2026-12-24 22:39:51` | No | `git restore --source=HEAD -- src/content/data.py` |
| `src/content/models.py` | `10/8` (`+12/-13`) | `HEAD` (`1395571`) | `22:39` Ruff only | Clean in AO1; mtime `2026-12-24 22:39:51` | No | `git restore --source=HEAD -- src/content/models.py` |
| `src/decompiler/cfg.py` | `31/13` (`+44/-44`) | `HEAD` (`1395571`) | `22:39` Ruff only | Clean in AO1; mtime `2026-12-24 22:39:50` | No | `git restore --source=HEAD -- src/decompiler/cfg.py` |
| `src/decompiler/content_resolver.py` | `15/10` (`+16/-16`) | `HEAD` (`1395571`) | `22:39` Ruff only | Clean in AO1; mtime `2026-12-24 22:39:50` | No | `git restore --source=HEAD -- src/decompiler/content_resolver.py` |
| `src/decompiler/dsl_symbols.py` | `26/17` (`+37/-35`) | `HEAD` (`1395571`) | `22:39` Ruff only | Clean in AO1; mtime `2026-12-24 22:39:50` | No | `git restore --source=HEAD -- src/decompiler/dsl_symbols.py` |
| `src/decompiler/instruction.py` | `8/6` (`+7/-9`) | `HEAD` (`1395571`) | `22:39` Ruff only | Clean in AO1; mtime `2026-12-24 22:39:50` | No | `git restore --source=HEAD -- src/decompiler/instruction.py` |
| `src/extract_registry.py` | `18/14` (`+17/-18`) | `HEAD` (`1395571`) | `22:39` Ruff only | Clean in AO1; mtime `2026-12-24 22:39:50` | No | `git restore --source=HEAD -- src/extract_registry.py` |
| `src/validator.py` | `8/6` (`+9/-8`) | `HEAD` (`1395571`) | `22:39` Ruff only | Clean in AO1; mtime `2026-12-24 22:39:51` | No | `git restore --source=HEAD -- src/validator.py` |
| `tests/corpus/control_flow/short_circuit_ladder.py` | `1/1` (`+1/-1`) | `HEAD` (`1395571`) | `22:39` Ruff only | Clean in AO1; mtime `2026-12-24 22:39:47` | No | `git restore --source=HEAD -- tests/corpus/control_flow/short_circuit_ladder.py` |
| `tests/optimizer_corpus.py` | `9/8` (`+8/-8`) | `HEAD` (`1395571`) | `22:39` Ruff only | Clean in AO1; mtime `2026-12-24 22:39:47` | No | `git restore --source=HEAD -- tests/optimizer_corpus.py` |
| `tests/test_cli_decompile_stdin.py` | `10/9` (`+10/-10`) | `HEAD` (`1395571`) | `22:39` Ruff only | Clean in AO1; mtime `2026-12-24 22:39:47` | No | `git restore --source=HEAD -- tests/test_cli_decompile_stdin.py` |
| `tests/test_comment_features.py` | `2/1` (`+1/-3`) | `HEAD` (`1395571`) | `22:39` Ruff only | Clean in AO1; mtime `2026-12-24 22:39:47` | No | `git restore --source=HEAD -- tests/test_comment_features.py` |
| `tests/test_content_dsl_integration.py` | `1/1` (`+2/-3`) | `HEAD` (`1395571`) | `22:39` Ruff only | Clean in AO1; mtime `2026-12-24 22:39:47` | No | `git restore --source=HEAD -- tests/test_content_dsl_integration.py` |
| `tests/test_decompiler_api_coverage.py` | `3/1` (`+3/-2`) | `HEAD` (`1395571`) | `22:39` Ruff only | Clean in AO1; mtime `2026-12-24 22:39:47` | No | `git restore --source=HEAD -- tests/test_decompiler_api_coverage.py` |
| `tests/test_loop_codegen.py` | `14/10` (`+18/-44`) | `HEAD` (`1395571`) | `22:39` Ruff only | Clean in AO1; mtime `2026-12-24 22:39:47` | No | `git restore --source=HEAD -- tests/test_loop_codegen.py` |
| `tests/test_milestone_a_codegen.py` | `1/1` (`+0/-1`) | `HEAD` (`1395571`) | `22:39` Ruff only | Clean in AO1; mtime `2026-12-24 22:39:47` | No | `git restore --source=HEAD -- tests/test_milestone_a_codegen.py` |
| `tests/test_p7_remediation_jvm.py` | `1/1` (`+1/-1`) | `HEAD` (`1395571`) | `22:39` Ruff only | Clean in AO1; mtime `2026-12-24 22:39:48` | No | `git restore --source=HEAD -- tests/test_p7_remediation_jvm.py` |
| `tests/test_p8_remediation.py` | `2/1` (`+0/-2`) | `HEAD` (`1395571`) | `22:39` Ruff only | Clean in AO1; mtime `2026-12-24 22:39:48` | No | `git restore --source=HEAD -- tests/test_p8_remediation.py` |
| `tests/test_p8_remediation_jvm.py` | `9/9` (`+8/-9`) | `HEAD` (`1395571`) | `22:39` Ruff only | Clean in AO1; mtime `2026-12-24 22:39:48` | No | `git restore --source=HEAD -- tests/test_p8_remediation_jvm.py` |
| `tests/test_tier3_runtime.py` | `2/1` (`+1/-2`) | `HEAD` (`1395571`) | `22:39` Ruff only | Clean in AO1; mtime `2026-12-24 22:39:49` | No | `git restore --source=HEAD -- tests/test_tier3_runtime.py` |
| `tests/test_ux_and_cli_compile_stdin.py` | `9/8` (`+9/-9`) | `HEAD` (`1395571`) | `22:39` Ruff only | Clean in AO1; mtime `2026-12-24 22:39:49` | No | `git restore --source=HEAD -- tests/test_ux_and_cli_compile_stdin.py` |

### 7.4 Mixed `19:44` `isort` + `22:39` Ruff Files — G6 (`160` Files, Scope A+C)

> Each file below was modified at `19:44` by `isort` (AO1 class shown) and then overwritten at `22:39` by Ruff. Non-import/annotation/body hunks (`2,968` of `3,315` `-U0` hunks) are purely `22:39` Ruff; import-block hunks (`347` `-U0` hunks) overlap `19:44` `isort`. No AL/AM hunks exist in any G6 file.

| File Path | Current State (`-U0`/`-U3`, `+/-`) | AO1 Pre-Ruff Class | Intended State | Source Removed | AL/AM? | Recovery Method |
| --- | :---: | --- | --- | --- | :---: | --- |
| `mlog/__init__.py` | `16/15` (`+131/-136`) | `IMPORT_SORTING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- mlog/__init__.py` |
| `mlog/beta/__init__.pyi` | `30/15` (`+38/-39`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- mlog/beta/__init__.pyi` |
| `mlog/comments.py` | `11/8` (`+10/-13`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- mlog/comments.py` |
| `mlog/compiler.py` | `82/57` (`+103/-117`) | `IMPORT_SORTING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- mlog/compiler.py` |
| `mlog/constants.py` | `13/5` (`+11/-12`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- mlog/constants.py` |
| `mlog/content/__init__.py` | `3/2` (`+77/-77`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- mlog/content/__init__.py` |
| `mlog/content/registry.py` | `44/22` (`+45/-51`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- mlog/content/registry.py` |
| `mlog/content_analyzer.py` | `96/43` (`+147/-146`) | `IMPORT_SORTING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- mlog/content_analyzer.py` |
| `mlog/content_cache.py` | `126/83` (`+172/-177`) | `IMPORT_SORTING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- mlog/content_cache.py` |
| `mlog/content_dataflow.py` | `299/190` (`+524/-539`) | `IMPORT_SORTING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- mlog/content_dataflow.py` |
| `mlog/content_explain.py` | `29/19` (`+38/-50`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- mlog/content_explain.py` |
| `mlog/content_validator.py` | `93/43` (`+120/-127`) | `IMPORT_SORTING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- mlog/content_validator.py` |
| `mlog/decompiler/__init__.py` | `25/5` (`+77/-84`) | `IMPORT_SORTING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- mlog/decompiler/__init__.py` |
| `mlog/decompiler/__init__.pyi` | `24/4` (`+114/-138`) | `IMPORT_SORTING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- mlog/decompiler/__init__.pyi` |
| `mlog/decompiler/dataflow.py` | `36/22` (`+35/-43`) | `IMPORT_SORTING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- mlog/decompiler/dataflow.py` |
| `mlog/decompiler/errors.py` | `5/2` (`+2/-4`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- mlog/decompiler/errors.py` |
| `mlog/decompiler/expression.py` | `20/16` (`+23/-24`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- mlog/decompiler/expression.py` |
| `mlog/decompiler/function_analyzer.py` | `34/21` (`+60/-59`) | `IMPORT_SORTING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- mlog/decompiler/function_analyzer.py` |
| `mlog/decompiler/function_ir.py` | `15/8` (`+23/-22`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- mlog/decompiler/function_ir.py` |
| `mlog/decompiler/naming.py` | `17/12` (`+18/-21`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- mlog/decompiler/naming.py` |
| `mlog/decompiler/parser.py` | `6/5` (`+5/-6`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- mlog/decompiler/parser.py` |
| `mlog/decompiler/semantics.py` | `18/10` (`+22/-30`) | `IMPORT_SORTING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- mlog/decompiler/semantics.py` |
| `mlog/decompiler/sourcemap.py` | `42/18` (`+53/-55`) | `IMPORT_SORTING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- mlog/decompiler/sourcemap.py` |
| `mlog/decompiler/structured_ir.py` | `25/18` (`+36/-38`) | `IMPORT_SORTING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- mlog/decompiler/structured_ir.py` |
| `mlog/decompiler/structurer.py` | `49/33` (`+73/-71`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- mlog/decompiler/structurer.py` |
| `mlog/emitter.py` | `7/4` (`+6/-8`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- mlog/emitter.py` |
| `mlog/errors.py` | `6/3` (`+6/-6`) | `IMPORT_SORTING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- mlog/errors.py` |
| `mlog/extract_content.py` | `50/26` (`+78/-81`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- mlog/extract_content.py` |
| `mlog/ir.py` | `6/2` (`+5/-5`) | `IMPORT_SORTING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- mlog/ir.py` |
| `mlog/metadata.py` | `44/22` (`+49/-56`) | `IMPORT_SORTING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- mlog/metadata.py` |
| `mlog/mindustry_validator.py` | `33/17` (`+66/-64`) | `IMPORT_SORTING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- mlog/mindustry_validator.py` |
| `mlog/mlog_registry.py` | `10/7` (`+11/-11`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- mlog/mlog_registry.py` |
| `mlog/optimizer.py` | `85/64` (`+133/-143`) | `IMPORT_SORTING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- mlog/optimizer.py` |
| `mlog/parser.py` | `33/14` (`+71/-72`) | `IMPORT_SORTING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- mlog/parser.py` |
| `src/beta/__init__.pyi` | `30/15` (`+38/-39`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- src/beta/__init__.pyi` |
| `src/comments.py` | `11/8` (`+10/-13`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- src/comments.py` |
| `src/compiler.py` | `82/57` (`+103/-117`) | `IMPORT_SORTING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- src/compiler.py` |
| `src/constants.py` | `13/5` (`+11/-12`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- src/constants.py` |
| `src/content/__init__.py` | `3/2` (`+77/-77`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- src/content/__init__.py` |
| `src/content/registry.py` | `44/22` (`+45/-51`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- src/content/registry.py` |
| `src/content_analyzer.py` | `96/43` (`+147/-146`) | `IMPORT_SORTING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- src/content_analyzer.py` |
| `src/content_cache.py` | `126/83` (`+172/-177`) | `IMPORT_SORTING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- src/content_cache.py` |
| `src/content_dataflow.py` | `299/190` (`+524/-539`) | `IMPORT_SORTING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- src/content_dataflow.py` |
| `src/content_explain.py` | `29/19` (`+38/-50`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- src/content_explain.py` |
| `src/content_validator.py` | `93/43` (`+120/-127`) | `IMPORT_SORTING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- src/content_validator.py` |
| `src/decompiler/__init__.py` | `25/5` (`+77/-84`) | `IMPORT_SORTING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- src/decompiler/__init__.py` |
| `src/decompiler/__init__.pyi` | `24/4` (`+114/-138`) | `IMPORT_SORTING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- src/decompiler/__init__.pyi` |
| `src/decompiler/dataflow.py` | `36/22` (`+35/-43`) | `IMPORT_SORTING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- src/decompiler/dataflow.py` |
| `src/decompiler/errors.py` | `5/2` (`+2/-4`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- src/decompiler/errors.py` |
| `src/decompiler/expression.py` | `20/16` (`+23/-24`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- src/decompiler/expression.py` |
| `src/decompiler/function_analyzer.py` | `34/21` (`+60/-59`) | `IMPORT_SORTING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- src/decompiler/function_analyzer.py` |
| `src/decompiler/function_ir.py` | `15/8` (`+23/-22`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- src/decompiler/function_ir.py` |
| `src/decompiler/naming.py` | `17/12` (`+18/-21`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- src/decompiler/naming.py` |
| `src/decompiler/parser.py` | `6/5` (`+5/-6`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- src/decompiler/parser.py` |
| `src/decompiler/semantics.py` | `18/10` (`+22/-30`) | `IMPORT_SORTING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- src/decompiler/semantics.py` |
| `src/decompiler/sourcemap.py` | `42/18` (`+53/-55`) | `IMPORT_SORTING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- src/decompiler/sourcemap.py` |
| `src/decompiler/structured_ir.py` | `25/18` (`+36/-38`) | `IMPORT_SORTING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- src/decompiler/structured_ir.py` |
| `src/decompiler/structurer.py` | `49/33` (`+73/-71`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- src/decompiler/structurer.py` |
| `src/emitter.py` | `7/4` (`+6/-8`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- src/emitter.py` |
| `src/errors.py` | `6/3` (`+6/-6`) | `IMPORT_SORTING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- src/errors.py` |
| `src/extract_content.py` | `50/26` (`+78/-81`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- src/extract_content.py` |
| `src/ir.py` | `6/2` (`+5/-5`) | `IMPORT_SORTING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- src/ir.py` |
| `src/metadata.py` | `44/22` (`+49/-56`) | `IMPORT_SORTING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- src/metadata.py` |
| `src/mindustry_validator.py` | `33/17` (`+66/-64`) | `IMPORT_SORTING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- src/mindustry_validator.py` |
| `src/mlog.py` | `17/12` (`+21/-171`) | `IMPORT_SORTING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- src/mlog.py` |
| `src/mlog_registry.py` | `10/7` (`+11/-11`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- src/mlog_registry.py` |
| `src/optimizer.py` | `85/64` (`+133/-143`) | `IMPORT_SORTING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- src/optimizer.py` |
| `src/parser.py` | `33/14` (`+71/-72`) | `IMPORT_SORTING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- src/parser.py` |
| `tests/_mypy_helper.py` | `4/2` (`+3/-4`) | `IMPORT_SORTING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/_mypy_helper.py` |
| `tests/content_verification_harness.py` | `19/13` (`+25/-28`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/content_verification_harness.py` |
| `tests/execution_trace_harness.py` | `22/12` (`+28/-31`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/execution_trace_harness.py` |
| `tests/optimizer_diff_harness.py` | `18/13` (`+27/-26`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/optimizer_diff_harness.py` |
| `tests/test_aug_assign.py` | `1/1` (`+1/-1`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/test_aug_assign.py` |
| `tests/test_bitwise_support.py` | `4/2` (`+4/-4`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/test_bitwise_support.py` |
| `tests/test_block_array.py` | `5/3` (`+4/-4`) | `IMPORT_SORTING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/test_block_array.py` |
| `tests/test_builtins_and_properties.py` | `3/1` (`+6/-5`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/test_builtins_and_properties.py` |
| `tests/test_cli_clipboard.py` | `1/1` (`+0/-1`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/test_cli_clipboard.py` |
| `tests/test_comment_to_print.py` | `1/1` (`+0/-2`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/test_comment_to_print.py` |
| `tests/test_constant_folding.py` | `6/4` (`+7/-17`) | `IMPORT_SORTING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/test_constant_folding.py` |
| `tests/test_content_analyzer.py` | `3/1` (`+0/-4`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/test_content_analyzer.py` |
| `tests/test_content_api.py` | `3/3` (`+1/-2`) | `IMPORT_SORTING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/test_content_api.py` |
| `tests/test_content_cache.py` | `5/2` (`+3/-5`) | `IMPORT_SORTING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/test_content_cache.py` |
| `tests/test_content_dataflow.py` | `4/1` (`+2/-3`) | `IMPORT_SORTING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/test_content_dataflow.py` |
| `tests/test_content_explain.py` | `3/2` (`+2/-2`) | `IMPORT_SORTING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/test_content_explain.py` |
| `tests/test_content_validator.py` | `4/1` (`+2/-3`) | `IMPORT_SORTING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/test_content_validator.py` |
| `tests/test_control_namespace.py` | `2/1` (`+2/-2`) | `IMPORT_SORTING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/test_control_namespace.py` |
| `tests/test_corpus_hardening.py` | `8/8` (`+7/-9`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/test_corpus_hardening.py` |
| `tests/test_cross_module_interprocedural.py` | `16/9` (`+17/-18`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/test_cross_module_interprocedural.py` |
| `tests/test_decompiler_control_flow_realworld.py` | `2/1` (`+1/-3`) | `IMPORT_SORTING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/test_decompiler_control_flow_realworld.py` |
| `tests/test_decompiler_dest_var_recovery.py` | `1/1` (`+4/-1`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/test_decompiler_dest_var_recovery.py` |
| `tests/test_decompiler_full_coverage.py` | `13/11` (`+12/-17`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/test_decompiler_full_coverage.py` |
| `tests/test_decompiler_imports.py` | `2/1` (`+1/-7`) | `IMPORT_SORTING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/test_decompiler_imports.py` |
| `tests/test_decompiler_phase1.py` | `2/1` (`+3/-7`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/test_decompiler_phase1.py` |
| `tests/test_decompiler_phase2.py` | `5/1` (`+0/-7`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/test_decompiler_phase2.py` |
| `tests/test_decompiler_phase3.py` | `2/1` (`+0/-12`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/test_decompiler_phase3.py` |
| `tests/test_decompiler_phase4.py` | `1/1` (`+0/-6`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/test_decompiler_phase4.py` |
| `tests/test_decompiler_temporaries.py` | `1/1` (`+0/-1`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/test_decompiler_temporaries.py` |
| `tests/test_differential_and_metamorphic.py` | `8/5` (`+6/-10`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/test_differential_and_metamorphic.py` |
| `tests/test_draw_clear.py` | `2/1` (`+2/-1`) | `IMPORT_SORTING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/test_draw_clear.py` |
| `tests/test_draw_namespace.py` | `2/1` (`+3/-2`) | `IMPORT_SORTING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/test_draw_namespace.py` |
| `tests/test_fstring_formatting.py` | `3/2` (`+3/-2`) | `IMPORT_SORTING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/test_fstring_formatting.py` |
| `tests/test_imports_and_stub.py` | `9/5` (`+5/-9`) | `IMPORT_SORTING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/test_imports_and_stub.py` |
| `tests/test_interprocedural_dataflow.py` | `1/1` (`+1/-1`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/test_interprocedural_dataflow.py` |
| `tests/test_ir_optimizer.py` | `1/1` (`+0/-1`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/test_ir_optimizer.py` |
| `tests/test_lattice_diagnostic_provenance.py` | `5/3` (`+2/-4`) | `IMPORT_SORTING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/test_lattice_diagnostic_provenance.py` |
| `tests/test_local_array.py` | `5/2` (`+3/-4`) | `IMPORT_SORTING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/test_local_array.py` |
| `tests/test_loop_jvm_differential.py` | `17/8` (`+21/-49`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/test_loop_jvm_differential.py` |
| `tests/test_memory_bank_header_protocol.py` | `2/1` (`+1/-1`) | `IMPORT_SORTING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/test_memory_bank_header_protocol.py` |
| `tests/test_milestone_c_jvm.py` | `2/1` (`+1/-1`) | `IMPORT_SORTING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/test_milestone_c_jvm.py` |
| `tests/test_milestone_d_decompiler.py` | `1/1` (`+0/-1`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/test_milestone_d_decompiler.py` |
| `tests/test_milestone_d_jvm.py` | `1/1` (`+1/-1`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/test_milestone_d_jvm.py` |
| `tests/test_milestone_e_decompiler.py` | `1/1` (`+0/-5`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/test_milestone_e_decompiler.py` |
| `tests/test_milestone_f_decompiler.py` | `3/1` (`+0/-5`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/test_milestone_f_decompiler.py` |
| `tests/test_milestone_f_frontend_perf.py` | `3/1` (`+10/-2`) | `IMPORT_SORTING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/test_milestone_f_frontend_perf.py` |
| `tests/test_milestone_f_jvm.py` | `1/1` (`+1/-1`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/test_milestone_f_jvm.py` |
| `tests/test_milestone_g_dsl_symbols.py` | `4/1` (`+1/-3`) | `IMPORT_SORTING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/test_milestone_g_dsl_symbols.py` |
| `tests/test_milestone_i_lexical_scope.py` | `2/1` (`+6/-3`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/test_milestone_i_lexical_scope.py` |
| `tests/test_milestone_k_jvm.py` | `1/1` (`+3/-3`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/test_milestone_k_jvm.py` |
| `tests/test_milestone_k_optimizer.py` | `1/1` (`+0/-1`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/test_milestone_k_optimizer.py` |
| `tests/test_milestone_l_scope.py` | `3/1` (`+7/-4`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/test_milestone_l_scope.py` |
| `tests/test_milestone_m_decompiler_fidelity.py` | `1/1` (`+0/-1`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/test_milestone_m_decompiler_fidelity.py` |
| `tests/test_milestone_m_jvm.py` | `1/1` (`+0/-1`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/test_milestone_m_jvm.py` |
| `tests/test_milestone_n_execution_fidelity.py` | `6/2` (`+6/-7`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/test_milestone_n_execution_fidelity.py` |
| `tests/test_milestone_n_jvm.py` | `19/6` (`+21/-23`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/test_milestone_n_jvm.py` |
| `tests/test_milestone_p_jvm.py` | `16/5` (`+20/-21`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/test_milestone_p_jvm.py` |
| `tests/test_milestone_p_roundtrip_audit.py` | `7/2` (`+13/-10`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/test_milestone_p_roundtrip_audit.py` |
| `tests/test_milestone_r_jvm.py` | `2/1` (`+1/-1`) | `IMPORT_SORTING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/test_milestone_r_jvm.py` |
| `tests/test_milestone_r_optimizer.py` | `2/1` (`+1/-1`) | `IMPORT_SORTING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/test_milestone_r_optimizer.py` |
| `tests/test_milestone_t_perf.py` | `4/2` (`+3/-3`) | `IMPORT_SORTING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/test_milestone_t_perf.py` |
| `tests/test_milestone_u_compat.py` | `2/2` (`+1/-4`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/test_milestone_u_compat.py` |
| `tests/test_min_max_support.py` | `2/1` (`+1/-1`) | `IMPORT_SORTING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/test_min_max_support.py` |
| `tests/test_noop.py` | `7/6` (`+6/-6`) | `IMPORT_SORTING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/test_noop.py` |
| `tests/test_p1_ergonomics.py` | `3/1` (`+3/-3`) | `IMPORT_SORTING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/test_p1_ergonomics.py` |
| `tests/test_p2_ergonomics.py` | `3/1` (`+9/-3`) | `IMPORT_SORTING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/test_p2_ergonomics.py` |
| `tests/test_p3_ergonomics.py` | `6/1` (`+4/-9`) | `IMPORT_SORTING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/test_p3_ergonomics.py` |
| `tests/test_p4_remediation.py` | `3/1` (`+7/-7`) | `IMPORT_SORTING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/test_p4_remediation.py` |
| `tests/test_p5_remediation.py` | `3/1` (`+2/-2`) | `IMPORT_SORTING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/test_p5_remediation.py` |
| `tests/test_phase1c.py` | `4/4` (`+4/-3`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/test_phase1c.py` |
| `tests/test_phase1d.py` | `6/5` (`+6/-5`) | `IMPORT_SORTING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/test_phase1d.py` |
| `tests/test_phase2_control_flow.py` | `3/2` (`+3/-2`) | `IMPORT_SORTING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/test_phase2_control_flow.py` |
| `tests/test_phase2_golden.py` | `3/2` (`+3/-2`) | `IMPORT_SORTING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/test_phase2_golden.py` |
| `tests/test_phase2_semantics.py` | `4/2` (`+3/-2`) | `IMPORT_SORTING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/test_phase2_semantics.py` |
| `tests/test_print_buffer_semantics.py` | `12/12` (`+30/-17`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/test_print_buffer_semantics.py` |
| `tests/test_project_analyzer.py` | `2/1` (`+0/-2`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/test_project_analyzer.py` |
| `tests/test_property_and_cache_verification.py` | `5/4` (`+3/-5`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/test_property_and_cache_verification.py` |
| `tests/test_registry.py` | `6/2` (`+4/-21`) | `IMPORT_SORTING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/test_registry.py` |
| `tests/test_select_and_ternary.py` | `6/4` (`+4/-5`) | `IMPORT_SORTING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/test_select_and_ternary.py` |
| `tests/test_semantic_argument_recovery.py` | `5/1` (`+2/-4`) | `IMPORT_SORTING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/test_semantic_argument_recovery.py` |
| `tests/test_source_mapping.py` | `6/3` (`+3/-8`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/test_source_mapping.py` |
| `tests/test_tier4_audio_markers_and_final.py` | `2/1` (`+1/-1`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/test_tier4_audio_markers_and_final.py` |
| `tests/test_tier4_combat_spawning.py` | `2/1` (`+1/-6`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/test_tier4_combat_spawning.py` |
| `tests/test_tier4_messaging_and_cutscene.py` | `4/2` (`+6/-8`) | `IMPORT_SORTING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/test_tier4_messaging_and_cutscene.py` |
| `tests/test_tier4_rules_and_queries.py` | `2/1` (`+1/-7`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/test_tier4_rules_and_queries.py` |
| `tests/test_tier4_weather_and_effects.py` | `2/1` (`+1/-7`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/test_tier4_weather_and_effects.py` |
| `tests/test_tier4_world_state.py` | `3/1` (`+5/-8`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/test_tier4_world_state.py` |
| `tests/test_unified_array.py` | `2/2` (`+2/-2`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/test_unified_array.py` |
| `tests/test_unit_namespace.py` | `4/3` (`+5/-4`) | `IMPORT_SORTING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/test_unit_namespace.py` |
| `tests/test_vars_api.py` | `3/1` (`+7/-6`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tests/test_vars_api.py` |
| `tools/benchmark_compiler.py` | `37/26` (`+44/-45`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tools/benchmark_compiler.py` |
| `tools/build_harness.py` | `1/1` (`+2/-3`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `HEAD` (`1395571`) | `22:39` Ruff + overlapped `19:44` `isort` | No | `git restore --source=HEAD -- tools/build_harness.py` |

### 7.5 Mixed AL/AM + External Formatter Files — G7 (`3` Files, Selective Hunk Restore)

| File Path | Current State (`-U0`/`-U3`, `+/-`) | Intended State | Source Removed | AL/AM? | Recovery Method |
| --- | :---: | --- | --- | :---: | --- |
| `mlog/mindustry_discovery.py` | `41/26` (`+71/-58`) | `HEAD` + preserved AL/AM hunks (§4) | Ruff hunks (Scope A); L29 blank line `isort` (Scope B) | **YES** | Selective hunk-level patch ONLY (never whole-file restore) |
| `run_tests.py` | `2/2` (`+2/-2`) | `HEAD` + preserved AL/AM hunks (§4) | Ruff hunks (Scope A); L29 blank line `isort` (Scope B) | **YES** | Selective hunk-level patch ONLY (never whole-file restore) |
| `src/mindustry_discovery.py` | `41/26` (`+71/-58`) | `HEAD` + preserved AL/AM hunks (§4) | Ruff hunks (Scope A); L29 blank line `isort` (Scope B) | **YES** | Selective hunk-level patch ONLY (never whole-file restore) |

### 7.6 Pure `19:44` `isort`-Only Files — G8 (`24` Files, Scope B — Separate Decision)

| File Path | Current State (`-U0`/`-U3`, `+/-`) | AO1 Class | Mtime | Intended State (Option 1) | Source Removed | AL/AM? | Recovery Method (Option 1) |
| --- | :---: | --- | --- | --- | --- | :---: | --- |
| `compiler.py` | `1/1` (`+1/-0`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `2026-12-24 19:44:39` | `HEAD` (`1395571`) | `19:44` `isort` only | No | `git restore --source=HEAD -- compiler.py` (if Scope B approved) |
| `examples/compiler/block_vs_variable.py` | `1/1` (`+1/-1`) | `IMPORT_SORTING_ONLY` | `2026-12-24 19:44:48` | `HEAD` (`1395571`) | `19:44` `isort` only | No | `git restore --source=HEAD -- examples/compiler/block_vs_variable.py` (if Scope B approved) |
| `examples/compiler/reactor_safety.py` | `1/1` (`+1/-1`) | `IMPORT_SORTING_ONLY` | `2026-12-24 19:44:48` | `HEAD` (`1395571`) | `19:44` `isort` only | No | `git restore --source=HEAD -- examples/compiler/reactor_safety.py` (if Scope B approved) |
| `examples/compiler/special_constants.py` | `1/1` (`+1/-1`) | `IMPORT_SORTING_ONLY` | `2026-12-24 19:44:48` | `HEAD` (`1395571`) | `19:44` `isort` only | No | `git restore --source=HEAD -- examples/compiler/special_constants.py` (if Scope B approved) |
| `examples/compiler/unit_operations.py` | `1/1` (`+1/-7`) | `IMPORT_SORTING_ONLY` | `2026-12-24 19:44:48` | `HEAD` (`1395571`) | `19:44` `isort` only | No | `git restore --source=HEAD -- examples/compiler/unit_operations.py` (if Scope B approved) |
| `examples/content_validation.py` | `1/1` (`+1/-4`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `2026-12-24 19:44:48` | `HEAD` (`1395571`) | `19:44` `isort` only | No | `git restore --source=HEAD -- examples/content_validation.py` (if Scope B approved) |
| `examples/dataflow_content_analysis.py` | `1/1` (`+1/-5`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `2026-12-24 19:44:48` | `HEAD` (`1395571`) | `19:44` `isort` only | No | `git restore --source=HEAD -- examples/dataflow_content_analysis.py` (if Scope B approved) |
| `mlog/__main__.py` | `1/1` (`+1/-0`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `2026-12-24 19:44:50` | `HEAD` (`1395571`) | `19:44` `isort` only | No | `git restore --source=HEAD -- mlog/__main__.py` (if Scope B approved) |
| `src/__init__.py` | `2/1` (`+1/-1`) | `IMPORT_SORTING_ONLY` | `2026-12-24 19:44:40` | `HEAD` (`1395571`) | `19:44` `isort` only | No | `git restore --source=HEAD -- src/__init__.py` (if Scope B approved) |
| `tests/corpus/compiler_generated/sensor_monitoring.py` | `1/1` (`+1/-1`) | `IMPORT_SORTING_ONLY` | `2026-12-24 19:44:47` | `HEAD` (`1395571`) | `19:44` `isort` only | No | `git restore --source=HEAD -- tests/corpus/compiler_generated/sensor_monitoring.py` (if Scope B approved) |
| `tests/corpus/mindustry_api/sensor_control_full.py` | `1/1` (`+1/-1`) | `IMPORT_SORTING_ONLY` | `2026-12-24 19:44:48` | `HEAD` (`1395571`) | `19:44` `isort` only | No | `git restore --source=HEAD -- tests/corpus/mindustry_api/sensor_control_full.py` (if Scope B approved) |
| `tests/test_cli_functions.py` | `1/1` (`+0/-1`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `2026-12-24 19:44:44` | `HEAD` (`1395571`) | `19:44` `isort` only | No | `git restore --source=HEAD -- tests/test_cli_functions.py` (if Scope B approved) |
| `tests/test_compiler_examples.py` | `1/1` (`+0/-1`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `2026-12-24 19:44:44` | `HEAD` (`1395571`) | `19:44` `isort` only | No | `git restore --source=HEAD -- tests/test_compiler_examples.py` (if Scope B approved) |
| `tests/test_decompiler_examples.py` | `2/1` (`+1/-1`) | `IMPORT_SORTING_ONLY` | `2026-12-24 19:44:43` | `HEAD` (`1395571`) | `19:44` `isort` only | No | `git restore --source=HEAD -- tests/test_decompiler_examples.py` (if Scope B approved) |
| `tests/test_decompiler_loops.py` | `2/1` (`+1/-1`) | `IMPORT_SORTING_ONLY` | `2026-12-24 19:44:45` | `HEAD` (`1395571`) | `19:44` `isort` only | No | `git restore --source=HEAD -- tests/test_decompiler_loops.py` (if Scope B approved) |
| `tests/test_decompiler_ucontrol_aliases.py` | `1/1` (`+1/-0`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `2026-12-24 19:44:45` | `HEAD` (`1395571`) | `19:44` `isort` only | No | `git restore --source=HEAD -- tests/test_decompiler_ucontrol_aliases.py` (if Scope B approved) |
| `tests/test_int_enum.py` | `2/1` (`+1/-1`) | `IMPORT_SORTING_ONLY` | `2026-12-24 19:44:45` | `HEAD` (`1395571`) | `19:44` `isort` only | No | `git restore --source=HEAD -- tests/test_int_enum.py` (if Scope B approved) |
| `tests/test_op_namespace.py` | `4/2` (`+4/-3`) | `IMPORT_SORTING_ONLY` | `2026-12-24 19:44:44` | `HEAD` (`1395571`) | `19:44` `isort` only | No | `git restore --source=HEAD -- tests/test_op_namespace.py` (if Scope B approved) |
| `tests/test_packaging_and_wheel.py` | `1/1` (`+0/-1`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `2026-12-24 19:44:45` | `HEAD` (`1395571`) | `19:44` `isort` only | No | `git restore --source=HEAD -- tests/test_packaging_and_wheel.py` (if Scope B approved) |
| `tests/test_phase1a.py` | `2/1` (`+3/-2`) | `IMPORT_SORTING_ONLY` | `2026-12-24 19:44:43` | `HEAD` (`1395571`) | `19:44` `isort` only | No | `git restore --source=HEAD -- tests/test_phase1a.py` (if Scope B approved) |
| `tests/test_phase1b.py` | `1/1` (`+1/-0`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `2026-12-24 19:44:43` | `HEAD` (`1395571`) | `19:44` `isort` only | No | `git restore --source=HEAD -- tests/test_phase1b.py` (if Scope B approved) |
| `tests/test_phase1e.py` | `1/1` (`+1/-0`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `2026-12-24 19:44:43` | `HEAD` (`1395571`) | `19:44` `isort` only | No | `git restore --source=HEAD -- tests/test_phase1e.py` (if Scope B approved) |
| `tests/test_phase1f.py` | `1/1` (`+1/-0`) | `WHITESPACE_OR_LINE_WRAPPING_ONLY` | `2026-12-24 19:44:43` | `HEAD` (`1395571`) | `19:44` `isort` only | No | `git restore --source=HEAD -- tests/test_phase1f.py` (if Scope B approved) |
| `tests/test_public_api_contracts.py` | `2/2` (`+1/-1`) | `IMPORT_SORTING_ONLY` | `2026-12-24 19:44:46` | `HEAD` (`1395571`) | `19:44` `isort` only | No | `git restore --source=HEAD -- tests/test_public_api_contracts.py` (if Scope B approved) |

---

## 8. Approval Gate & Unresolved Items

1. **Required explicit approval (Phase 3):** Please confirm which recovery option to execute in Phase 4:
   - **Option 1 (Recommended):** Scope A + Scope C + Scope B (restores G4, G5, G6, G8, and formatter-only hunks in G7; preserves G1, G2, G3, all AL/AM hunks in G7, and all 9 untracked files).
   - **Option 2:** Scope A + Scope C only (leaves G8's 24 `19:44` `isort`-only files and G7 L29 blank line untouched).
   - **Option 3:** Minimal AO2-failing files only (not recommended).
2. **Unresolved item left untouched:** Untracked `tests/test_milestone_al_jvm.py` has no `git HEAD` baseline (mtime `22:39:47`, created in AL prior to `19:44`). Confirm whether to leave its import formatting as-is for manual review during AL/AM commit prep.
3. **No mutation performed:** Repository working tree is unchanged except for creating this plan document (`docs/MILESTONE_AO3_RECOVERY_PLAN.md`).
