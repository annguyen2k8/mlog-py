# Milestone Y — Release Commit Review & Commit Plan (`mlog-py` `0.10.0`)

- **Date**: `2026-12-24`
- **Repository**: `https://github.com/annguyen2k8/mlog-py` (`origin`)
- **Branch / HEAD**: `main` at `85ef624` (`origin/main` at `beacb58`, **ahead 5 / behind 0**; `32` commits ahead of `v0.9.0` / `0596c23`)
- **Version Strings**: **`0.10.0`** (unchanged in Milestone Y)
- **Target Engine**: Mindustry v8 (`v160.7`)
- **Status**: **Commit plan ready for explicit maintainer approval.** (**Zero staging, commits, resets, rebases, tags, pushes, or uploads performed.**)

---

## Y1 — Git State Audit

| Check | Result | Evidence |
| --- | :---: | --- |
| Branch & tracking status | `main...origin/main [ahead 5]` | `git rev-list --left-right --count origin/main...HEAD` → `0 5` |
| Staged changes | **Empty (`0` files)** | `git diff --cached --stat` empty |
| Modified tracked files | **`22` files** | `1,307` insertions, `623` deletions (Milestones R–X + handoffs) |
| Untracked non-ignored files | **`18` prior + `1` new (`19` total)** | All Milestones R–Y; `0` scratch/unrelated/generated artifacts |
| `AGENTS.md` | **Unchanged** | `git diff --stat -- AGENTS.md` empty |
| Ignored `dist/` artifact | **Preserved, excluded** | `dist/mlog_py-0.8.0-py3-none-any.whl` ignored, untouched |
| `git diff --check` | **PASS** | Exit `0` |

**Total uncommitted working-tree entries after Milestone Y**: `22` modified tracked + `19` untracked = **`41` files**.

---

## Y2 — Critique of Milestone X's Proposed 6-Commit Grouping

Inspecting the actual hunks (`git diff`) and test imports surfaced **five concrete boundary issues** in `docs/MILESTONE_X_VERSION_BUMP.md`'s 6-commit proposal:

1. **`mlog/optimizer.py` / `src/optimizer.py` overlaps Milestones R–S, T, and U in the same hunks**:
   - Contains R–S correctness fixes (`_RAW_KEYWORD_INDICES`, opaque `IRRaw` barriers, Rule 3 checkpoint order / stale `def_sites[x]` clear), T speedups (`_classify_ir_raw_fast`, `_RAW_STATIC_INFO`, scoped caches, lazy basic-block setup), and U Python 3.9/subclass guards (`_SLOTS_KWARGS`, `Union[...]`, custom `IRNode` check in `_check_safe_layout`).
   - Placing `optimizer.py` inside a commit labeled "Milestones R–S" misrepresents T & U changes and forces awkward ordering. Splitting its `957`-line diff with `git add -p` across mirrored `mlog/` + `src/` files is error-prone and unnecessary.
2. **`mlog/emitter.py` / `src/emitter.py` and `mlog/validator.py` / `src/validator.py` overlap Milestones T and U**:
   - Both mix T's exact-type dispatch / scoped token caches with U's custom `IRNode` subclass `isinstance` fallbacks.
3. **`mlog/__init__.py` / `src/mlog.py` appeared twice in Milestone X's plan (Commits 4 and 6)**:
   - Each file contains only two 1-line hunks: U's `compile_py` docstring fix (`"PassThrough in Phase 1"` → `"conservative IR optimization passes (default: False)"`) and X's fallback version string (`"0.9.0"` → `"0.10.0"`).
   - `tests/test_milestone_u_compat.py:53` asserts `"PassThrough in Phase 1" not in mlog.compile_py.__doc__`, so the docstring hunk **must** land in or before the commit containing `test_milestone_u_compat.py`.
   - Keeping `mlog/__init__.py` + `src/mlog.py` whole in the consolidated R–U code commit guarantees `test_milestone_u_compat.py` passes and keeps the mirror pair byte-identical at every commit. *(Subtle caveat: the fallback `return "0.10.0"` line is never reached from a checkout containing `pyproject.toml` or from a wheel whose `METADATA` says `0.9.0`, so `mlog.__version__` and `test_packaging_and_wheel.py` remain `0.9.0` until Commit 7.)*
4. **Test/benchmark/report commits split cleanly with zero hunk overlap**:
   - R–S (`run_tests.py`, `optimizer_corpus.py`, `optimizer_diff_harness.py`, `test_milestone_r_*`, `test_milestone_s_*`, `MILESTONE_R/S`), T (`tools/benchmark_compiler.py`, `test_milestone_t_perf.py`, `MILESTONE_T`), and U (`test_milestone_u_compat.py`, `MILESTONE_U`) have **zero cross-imports** between each other once Commit 2 lands.
5. **Release docs & metadata ordering**:
   - `README.md` links to `.github/workflows/ci.yml` (line 33) and `docs/RELEASE_NOTES_0.10.0.md` (line 445) and describes `optimize=False` / `-O` / `2,200+` tests, so it belongs strictly in the final release commit after CI and all test commits.
   - `pyproject.toml` and `tests/test_packaging_and_wheel.py` must be committed together in the final release commit so packaging assertions match package metadata at every commit.

---

## Y3 — Unpushed L–Q Commit Inventory & Integration Review

All `5` local commits on `main` ahead of `origin/main` (`beacb58`) are intact and **must not be rewritten or squashed**:

| # | Commit | Date | Scope | Files | Dependency from R–Y |
| --- | :---: | --- | --- | :---: | --- |
| 1 | `459da04` | `2026-12-23` | Milestone L: scope-aware `is_content_shadowed()`, `_AST_DISPATCH` | `11` | Referenced in `CHANGELOG.md` / release notes; tested by full suite & U compat audit |
| 2 | `ed7e17a` | `2026-12-23` | Milestone N harness: `TRACE` mode in `MindustryHarness.java`, `trace_with_mindustry()`, `tests/execution_trace_harness.py` | `4` | **Direct hard dependency**: `optimizer_diff_harness.py`, `test_milestone_r_jvm.py`, `test_milestone_s_optimizer.py`, `test_milestone_s_jvm.py`, and `MindustryHarness.java` diff all build on `ed7e17a` |
| 3 | `c25e35b` | `2026-12-23` | Milestones M–P: decompiler semantic fidelity, loop/address-shift safety, semicolon & `select` validation | `26` | **Direct context dependency**: `run_tests.py` diff appends `r_jvm`/`s_jvm` immediately after `m/n/p_jvm`; referenced in `CHANGELOG.md` / release notes |
| 4 | `d79f19b` | `2026-12-23` | Milestone Q: integration review report & handoffs | `3` | Historical record; preserves chronological audit trail |
| 5 | `85ef624` | `2026-12-23` | Milestone Q: commit hashes & remote status handoff | `2` | Historical record; base `HEAD` for Milestone R–Y diffs |

**History & Metadata Checks**:
- **Unavailable commit references**: Checked all `30` 7-character commit hashes cited in `CHANGELOG.md` (`24` unique) and `docs/RELEASE_NOTES_0.10.0.md` (`6` unique) via `git cat-file -e` → **`30 / 30` resolve to reachable commits**.
- **Committed vs uncommitted clarity**: `CHANGELOG.md` uses `## [0.10.0] - Unreleased` and `docs/RELEASE_NOTES_0.10.0.md` marks `0.10.0` as `(Prepared; not yet tagged or published)`, accurately separating `0596c23`, `c4e05c3`–`beacb58`, unpushed `L–Q`, and uncommitted `R–X`.
- **Linearity**: Committing the 7-commit sequence below directly on top of `85ef624` produces a linear, bisectable `12`-commit delta above `origin/main` (`beacb58`) with zero history rewrites.

---

## Y4 — Exact Proposed Local Commit Plan (7 Commits, 41 Files)

*(No `git add -p` required; every `mlog/` ↔ `src/` mirror pair stays atomically identical at every commit; zero files duplicated or omitted: `1 + 14 + 9 + 3 + 2 + 1 + 11 = 41`.)*

### Commit 1 — `test(harness): fix arc.Events listener leak in MindustryHarness.resetWorld()`
- **Files (`1`)**: `tools/harness/MindustryHarness.java`
- **Purpose & Scope**: Reuse `Vars.indexer` and `Vars.spawner` across `resetWorld()` calls to eliminate the `O(N^2)` listener leak (`35.2×` JVM speedup).
- **Dependencies**: Requires `ed7e17a` (already committed).
- **Verification**: Milestone S JVM harness benchmark (`1197.88s` → `33.98s`), Milestone V `--jvm` (`726/726`).

### Commit 2 — `fix(compiler): integrate optimizer equivalence, hot-path speedups, and Py3.9/IR compat (Milestones R–U)`
- **Files (`14` — `7` synchronized `mlog/` ↔ `src/` pairs)**:
  - `mlog/optimizer.py`, `src/optimizer.py`
  - `mlog/compiler.py`, `src/compiler.py`
  - `mlog/emitter.py`, `src/emitter.py`
  - `mlog/validator.py`, `src/validator.py`
  - `mlog/ir.py`, `src/ir.py`
  - `mlog/errors.py`, `src/errors.py`
  - `mlog/__init__.py`, `src/mlog.py`
- **Purpose & Scope**: Combines all overlapping R–U source edits cleanly while preserving `45/45` mirror parity and `optimize=False` default: R–S `_RAW_KEYWORD_INDICES` / opaque `IRRaw` barriers / Rule 3 fixes, T exact-type dispatch & scoped caches / `_RAW_STATIC_INFO` / lazy BB setup, U `_SLOTS_KWARGS` / `Union[...]` Python 3.9 static compatibility / custom `IRNode` subclass fallbacks / `compile_py` docstring fix.
- **Caveat (transparent)**: `mlog/__init__.py:205` and `src/mlog.py:205` carry the fallback `return "0.10.0"` line. It is only reached if `pyproject.toml` and dist metadata are both absent; `mlog.__version__` and `test_packaging_and_wheel.py` continue reporting `0.9.0` until Commit 7. *(Optional: split those two 1-line hunks into Commit 7 using `git add -p mlog/__init__.py src/mlog.py` if strict version-string isolation is preferred.)*
- **Dependencies**: Independent of Commit 1; required by Commits 3, 4, 5, 6, and 7.
- **Verification**: `1480/1480` fast (Milestone X), `726/726` JVM (Milestone V), `45/45` mirror match.

### Commit 3 — `test(optimizer): add equivalence harness, 127-case corpus, and R–S regression suites`
- **Files (`9`)**:
  - `run_tests.py`
  - `tests/optimizer_corpus.py`
  - `tests/optimizer_diff_harness.py`
  - `tests/test_milestone_r_optimizer.py`
  - `tests/test_milestone_r_jvm.py`
  - `tests/test_milestone_s_optimizer.py`
  - `tests/test_milestone_s_jvm.py`
  - `docs/MILESTONE_R_OPTIMIZER_EQUIVALENCE.md`
  - `docs/MILESTONE_S_OPTIMIZER_INTEGRATION.md`
- **Purpose & Scope**: Registers `test_milestone_r_jvm` and `test_milestone_s_jvm`, adds differential optimizer equivalence harness and 127-case corpus, and archives R–S verification reports.
- **Dependencies**: Requires `ed7e17a`, `c25e35b`, Commit 1 (for fast JVM execution), and Commit 2.
- **Verification**: Included in `--fast` (`1480/1480`) and `--jvm` (`726/726`).

### Commit 4 — `perf(compiler): add 20-workload benchmark suite and Milestone T perf tests`
- **Files (`3`)**:
  - `tools/benchmark_compiler.py`
  - `tests/test_milestone_t_perf.py`
  - `docs/MILESTONE_T_COMPILER_PERFORMANCE.md`
- **Purpose & Scope**: Persistent deterministic compiler benchmark suite (`--compare`, `--jvm`, `--cold-start`), Milestone T regression tests, and performance report.
- **Dependencies**: Requires Commit 2.
- **Verification**: Included in `--fast` (`1480/1480`); `20/20` benchmark `eq=True` (Milestone V).

### Commit 5 — `test(compat): add Milestone U API, typing, and Python 3.9 compatibility suite`
- **Files (`2`)**:
  - `tests/test_milestone_u_compat.py`
  - `docs/MILESTONE_U_API_COMPATIBILITY.md`
- **Purpose & Scope**: Guards public API contracts, custom `IRNode` subclass safeguards, `compile_py.__doc__` accuracy, and Python 3.9 static compatibility.
- **Dependencies**: Requires Commit 2 (specifically `mlog/__init__.py` docstring fix and U's guards).
- **Verification**: Included in `--fast` (`1480/1480`).

### Commit 6 — `ci: add Python 3.9–3.14 test and packaging verification matrix`
- **Files (`1`)**: `.github/workflows/ci.yml`
- **Purpose & Scope**: Adds GitHub Actions workflow testing `run_tests.py --fast`, wheel/sdist build, and clean-venv `/tmp` smoke tests across Python `3.9`–`3.14`.
- **Dependencies**: Requires Commit 2 (Python 3.9 static compat) and Commit 3 (`run_tests.py`).
- **Verification**: `bash -n` on embedded script passed in Milestone W; **0 remote runs yet**.

### Commit 7 — `chore(release): prepare mlog-py 0.10.0`
- **Files (`11`)**:
  - `pyproject.toml`
  - `tests/test_packaging_and_wheel.py`
  - `CHANGELOG.md`
  - `README.md`
  - `docs/RELEASE_NOTES_0.10.0.md`
  - `docs/MILESTONE_V_RELEASE_CANDIDATE.md`
  - `docs/MILESTONE_W_FINAL_FREEZE.md`
  - `docs/MILESTONE_X_VERSION_BUMP.md`
  - `docs/MILESTONE_Y_COMMIT_REVIEW.md`
  - `docs/HANDOFF.md`
  - `.agents/memory/handoff.md`
- **Purpose & Scope**: Finalizes `0.10.0` metadata and packaging expectation together, restores `[0.9.0] - 2026-11-08` and adds `[0.10.0]` in `CHANGELOG.md`, updates `README.md`, adds `docs/RELEASE_NOTES_0.10.0.md`, and records Milestones V–Y reports and handoffs.
- **Dependencies**: Requires Commits 1–6 so all referenced code, tests, and `.github/workflows/ci.yml` exist in git history.
- **Verification**: `tests.test_packaging_and_wheel` (`7/7`), `--fast` (`1480/1480`), isolated wheel/sdist clean installs (`0.10.0`, `150` exports).

### Copy-Paste-Ready Commands (Do NOT Execute Automatically)

```bash
# Commit 1: JVM harness listener leak fix
git add tools/harness/MindustryHarness.java
git commit -m "test(harness): fix arc.Events listener leak in MindustryHarness.resetWorld()"

# Commit 2: Synchronized R-U compiler/optimizer/backend/compat source pairs
git add mlog/optimizer.py src/optimizer.py \
        mlog/compiler.py src/compiler.py \
        mlog/emitter.py src/emitter.py \
        mlog/validator.py src/validator.py \
        mlog/ir.py src/ir.py \
        mlog/errors.py src/errors.py \
        mlog/__init__.py src/mlog.py
git commit -m "fix(compiler): integrate optimizer equivalence, hot-path speedups, and Py3.9/IR compat (Milestones R-U)"

# Commit 3: R-S optimizer equivalence harness, corpus, tests, and reports
git add run_tests.py \
        tests/optimizer_corpus.py \
        tests/optimizer_diff_harness.py \
        tests/test_milestone_r_optimizer.py \
        tests/test_milestone_r_jvm.py \
        tests/test_milestone_s_optimizer.py \
        tests/test_milestone_s_jvm.py \
        docs/MILESTONE_R_OPTIMIZER_EQUIVALENCE.md \
        docs/MILESTONE_S_OPTIMIZER_INTEGRATION.md
git commit -m "test(optimizer): add equivalence harness, 127-case corpus, and R-S regression suites"

# Commit 4: T benchmark tool, perf tests, and report
git add tools/benchmark_compiler.py \
        tests/test_milestone_t_perf.py \
        docs/MILESTONE_T_COMPILER_PERFORMANCE.md
git commit -m "perf(compiler): add 20-workload benchmark suite and Milestone T perf tests"

# Commit 5: U compatibility tests and report
git add tests/test_milestone_u_compat.py \
        docs/MILESTONE_U_API_COMPATIBILITY.md
git commit -m "test(compat): add Milestone U API, typing, and Python 3.9 compatibility suite"

# Commit 6: GitHub Actions CI matrix
git add .github/workflows/ci.yml
git commit -m "ci: add Python 3.9-3.14 test and packaging verification matrix"

# Commit 7: 0.10.0 release metadata, changelog, release notes, and V-Y reports/handoffs
git add pyproject.toml \
        tests/test_packaging_and_wheel.py \
        CHANGELOG.md \
        README.md \
        docs/RELEASE_NOTES_0.10.0.md \
        docs/MILESTONE_V_RELEASE_CANDIDATE.md \
        docs/MILESTONE_W_FINAL_FREEZE.md \
        docs/MILESTONE_X_VERSION_BUMP.md \
        docs/MILESTONE_Y_COMMIT_REVIEW.md \
        docs/HANDOFF.md \
        .agents/memory/handoff.md
git commit -m "chore(release): prepare mlog-py 0.10.0"

# Post-commit sanity check (should report clean tree, ahead 12)
git status --short --branch
git log --oneline -n 13
```

---

## Y5 — Final Verification

No source, test, version, or build files changed after Milestone X, so expensive suites were not rerun.

| Check | Result |
| --- | :---: |
| `mlog.__version__` / `src.mlog.__version__` / `pyproject.toml` / `test_packaging_and_wheel.py` / `python -m mlog --version` | **PASS** (all `0.10.0`) |
| `inspect.signature(mlog.compile_py).parameters["optimize"].default` | **PASS** (`False`) |
| `mlog/` ↔ `src/` `.py` mirror (excl. `mlog/__main__.py`, `mlog/mlog.py`) | **PASS** (`45 / 45`, `0` mismatches) |
| `.pyi` stub mirror | **PASS** (`6 / 6` pairs, `0` mismatches) |
| `CHANGELOG.md` history vs `0596c23` | **PASS** (`0` deletions; `[0.9.0] - 2026-11-08` intact) |
| `docs/RELEASE_NOTES_0.10.0.md` present & `docs/RELEASE_NOTES_0.9.0.md` absent | **PASS** |
| All commit SHAs referenced in `CHANGELOG.md` / `RELEASE_NOTES_0.10.0.md` | **PASS** (`30 / 30` reachable) |
| `git diff --cached --stat` / `AGENTS.md` / `git diff --check` | **PASS** (empty / unchanged / exit `0`) |
| Milestone X baseline tests (no code changes since X) | `tests.test_packaging_and_wheel`: `7/7`, `--fast`: `1480/1480`, Milestone V `--jvm`: `726/726` |

---

## Remaining Risks, Publication Blockers & Explicit Maintainer Actions

1. **Approve and run the 7 local commits** above (or optionally split the 2 1-line fallback-version hunks in `mlog/__init__.py` / `src/mlog.py` into Commit 7 via `git add -p`).
2. **Remote CI not yet executed**: `.github/workflows/ci.yml` has `0` remote runs. Python `3.9`–`3.13` runtime compatibility is **not verified** until you push `main` (carrying `5` L–Q + `7` R–Y commits) and CI passes on all 6 versions (also verifying `setup-python@v7` supports `3.9`).
3. **Local packaging linters unavailable**: `twine check --strict` and `check-wheel-contents` are absent locally and run only in `.github/workflows/publish.yml`.
4. **Dirty local `dist/`**: Never upload stale `dist/mlog_py-0.8.0-py3-none-any.whl`; rely on `publish.yml`'s clean runner or build into a fresh temp directory.
5. **Release tagging (only after green CI)**: Create **annotated** tag `v0.10.0`, push tag, and publish GitHub Release `mlog-py v0.10.0` using `docs/RELEASE_NOTES_0.10.0.md` to trigger PyPI Trusted Publishing. *(Optional: note `CHANGELOG.md` is omitted from sdists per `MANIFEST.in`; add `include CHANGELOG.md` before tagging if desired.)*
6. **Optional cleanup**: Historical `v0.4.0` tag still lacks a GitHub Release (`HTTP 404`); non-blocking.
