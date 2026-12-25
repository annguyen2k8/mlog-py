# Milestone Q — L–P Integration Review & Commit Preparation

- **Date**: 2026-12-23
- **Branch**: `main`
- **HEAD**: `beacb58c97506ac2d7508261e9238beef5452010` (`Complete compiler correctness and optimizer milestones G-K`)
- **Status**: Complete (read-only audit & commit plan; **no** staging, commit, or push executed)
- **Target Engine**: Mindustry v8 (`v160.7`)

---

## 1. Q1 — Complete Git Change Inventory

At Milestone Q start (`git status --short`, `git diff --stat`, `git diff --check`, `git diff --cached --stat`):

- **Staged changes**: `0` files.
- **Tracked modified files**: `30` files (`2453` insertions, `510` deletions).
- **Untracked files**: `13` files (`2876` lines total across docs, trace harness, and tests).
- **After Milestone Q docs**: `30` modified + `14` untracked (`+ docs/MILESTONE_Q_INTEGRATION_REVIEW.md`) = **`44` working-tree entries**, `0` staged.
- **`git diff --check`**: exit `0` (no trailing whitespace or conflict markers).
- **`AGENTS.md`**: unchanged (`git diff AGENTS.md` empty).
- **`optimize=False` default**: preserved (`src/mlog.py:225`).
- **Generated / temporary artifacts**: none tracked or untracked (no stray `.class`, `.jar`, `__pycache__`, or scratch outputs in working tree).

### 1.1 Modified Tracked Files (30)

| File(s) | Diff (`+/-`) | Milestone(s) | Summary |
| --- | :---: | :---: | --- |
| `mlog/decompiler/content_resolver.py`, `src/decompiler/content_resolver.py` | +165 / -18 (each) | **L** | Scope-aware `is_content_shadowed()`, `_expr_reads_var()`, `_nodes_read_content()`, `_any_function_defines_content()`, raw instruction destination checks |
| `mlog/decompiler/dsl_symbols.py`, `src/decompiler/dsl_symbols.py` | +260 / -18 (each) | **L** | `_AST_DISPATCH` direct traversal table; `visit_If`, `_visit_try_stmt`, `visit_AugAssign`, comprehension `NamedExpr` (`:=`) scoping |
| `mlog/decompiler/function_ir.py`, `src/decompiler/function_ir.py` | +13 / -2 (each) | **L** | Per-function `content_aware_render_context(False)` when `is_content_shadowed(self)` |
| `mlog/decompiler/sourcemap.py`, `src/decompiler/sourcemap.py` | +13 / -2 (each) | **L** | Matching per-function `content_aware_render_context(False)` in `SourceMapEmitter` |
| `tools/harness/MindustryHarness.java` | +108 / -4 | **N** | `--trace` CLI flag, daemon `TRACE` command, `appendObservableCoreState()`, per-step `TRACE_STEP`/`TRACE_STATE_*` output |
| `mlog/mindustry_validator.py`, `src/mindustry_validator.py` | +115 / -0 (each) | **N** | `_parse_trace_output()`, `_MindustryDaemonClient.trace()`, `trace_with_mindustry()` |
| `mlog/decompiler/parser.py`, `src/decompiler/parser.py` | +14 / -0 (each) | **P** | Unquoted `;` raises `MlogParseError` (prevents infinite loop); `select` condition validated against `VALID_CONDITION_OPS` |
| `mlog/validator.py`, `src/validator.py` | +6 / -0 (each) | **P** | Unquoted `;` raises `ValidationError` in `tokenize_mlog_line()` |
| `mlog/decompiler/semantics.py`, `src/decompiler/semantics.py` | +59 / -10 (each) | **M + P** | M: color literals via `raw()`, non-identifier `defined_variables` & `format_semantic_argument()`. P: `parse_mlog_int()`, `parse_mlog_float()`, finite/64-bit `is_numeric_literal()` |
| `mlog/decompiler/expression.py`, `src/decompiler/expression.py` | +70 / -21 (each) | **M + P** | M: `unescape_mlog_string()`, `UnaryExpr("not")` precedence, `_COMPARISON_OPS` chaining parens, `UnaryExpr` left of `**`. P: `parse_mlog_int`/`parse_mlog_float` usage, negative `ConstantExpr` base of `**` |
| `mlog/decompiler/dataflow.py`, `src/decompiler/dataflow.py` | +73 / -27 (each) | **M + P** | M: `unescape_mlog_string()`, color literals, keyword checks, float `emod` folding guard. P: `parse_mlog_int`/`parse_mlog_float`, complex `pow` & 64-bit shift/int guards, `_unsafe_bitwise`, `dest.startswith("@")` guard |
| `mlog/decompiler/structured_ir.py`, `src/decompiler/structured_ir.py` | +64 / -43 (each) | **M + P** | M: color/non-identifier `format_operand()`, keyword guards, `quote_string_literal` destinations. P: `is_zero_operand()` via `parse_mlog_float()`, `ulocate` & `message` destination fallbacks |
| `mlog/decompiler/function_analyzer.py`, `src/decompiler/function_analyzer.py` | +50 / -64 (each) | **M + P** | M: `_has_unstructured_jumps()`, preamble-gap & shifted-function fallback, removed Convention 3. P: `is_special_register()` delegates to `is_numeric_literal()` |
| `mlog/decompiler/structurer.py`, `src/decompiler/structurer.py` | +217 / -25 (each) | **M + N + P** | M: `_address_shift_positions`, `_has_unsafe_address_shift`, conditional latch with `has_exit_jump`, `is_enclosing_else`, gap-exit scan. N: `_find_loop_max_gap_exit` shared by A0 & A, `pre_instrs` `later_pre_writes` & `all_pre_nodes`, Pattern C shift positions. P: `_has_non_return_counter_write()`, dropped `stop_address - 1` & constant `IfNode` shift positions |
| `run_tests.py` | +4 / -0 | **L + M + N + P** | Added `test_milestone_{l,m,n,p}_jvm` to `JVM_TEST_MODULES` |
| `docs/HANDOFF.md` | rewritten | **L→P→Q** | Latest consolidated handoff |
| `.agents/memory/handoff.md` | rewritten | **L→P→Q** | Shared agent memory handoff |

*(Note: `git diff --stat` reports combined `2453 insertions(+), 510 deletions(-)` across all 30 tracked files; per-file +/- counts above reflect the diff structure grouped by mirrored pair.)*

### 1.2 Untracked Files (13 pre-Q, 14 with Milestone Q doc)

| File | Lines | Milestone | Purpose |
| --- | ---: | :---: | --- |
| `docs/MILESTONE_L_DECOMPILER_SCOPE.md` | 99 | **L** | Scope & AST traversal report + benchmarks |
| `tests/test_milestone_l_scope.py` | 442 | **L** | 14 pure-Python scope & AST visitor tests |
| `tests/test_milestone_l_jvm.py` | 117 | **L** | 2 JVM differential tests |
| `docs/MILESTONE_M_DECOMPILER_FIDELITY.md` | 111 | **M** | Semantic fidelity audit report |
| `tests/test_milestone_m_decompiler_fidelity.py` | 227 | **M** | 11 pure-Python regression tests (incl. 32-file corpus mode/SourceMap parity) |
| `tests/test_milestone_m_jvm.py` | 197 | **M** | 4 JVM differential tests (incl. 30×2 corpus final-state parity) |
| `tests/execution_trace_harness.py` | 470 | **N** | Reusable `ExecutionTraceHarness` (TRACE + RUN-prefix fallback) |
| `docs/MILESTONE_N_EXECUTION_FIDELITY.md` | 148 | **N** | Execution trace & loop fidelity report |
| `tests/test_milestone_n_execution_fidelity.py` | 250 | **N** | 11 pure-Python trace, loop & unknown-opcode tests |
| `tests/test_milestone_n_jvm.py` | 242 | **N** | 5 JVM trace tests (incl. 30 corpus `content_aware=False` traces) |
| `docs/MILESTONE_P_ROUNDTRIP_AUDIT.md` | 107 | **P** | Full round-trip audit report & coverage matrix |
| `tests/test_milestone_p_roundtrip_audit.py` | 221 | **P** | 10 pure-Python parser/numeric/dataflow/CFG tests |
| `tests/test_milestone_p_jvm.py` | 245 | **P** | 3 JVM tests (incl. 30 corpus `content_aware=True` traces + 21 edge cases) |
| `docs/MILESTONE_Q_INTEGRATION_REVIEW.md` | — | **Q** | This integration review and commit preparation plan |

---

## 2. Q2 — Dependency Graph & Commit Grouping Analysis

```mermaid
flowchart TD
    HEAD["HEAD beacb58 (G-K)"]
    L["Commit 1: Milestone L (scope & AST dispatch, 11 files)"]
    N_HARNESS["Commit 2: Trace Harness Infra (N harness slice, 4 files)"]
    MNP["Commit 3: Milestones M, N & P (entangled decompiler/parser/tests/runner, 26 files)"]
    Q["Commit 4: Milestone Q docs & handoffs (3 files)"]

    HEAD --> L
    HEAD --> N_HARNESS
    L --> MNP
    N_HARNESS --> MNP
    MNP --> Q
```

### Why a naive 5-commit split (`L / M / N / P / docs`) is **NOT** safe at file granularity

1. **6 mirrored source pairs (`12` files) are entangled across M, N, and P**:
   - `semantics.py`, `expression.py`, `dataflow.py`, `structured_ir.py`, `function_analyzer.py` (M + P)
   - `structurer.py` (M + N + P — interlocking hunks around `_address_shift_positions`, `_has_unsafe_address_shift`, `_find_loop_max_gap_exit`, and `_structure_range`)
2. **Cross-milestone test coupling**:
   - `tests/test_milestone_n_execution_fidelity.py` tests both `execution_trace_harness.py` (N) and `structurer.py` fixes (N, layered on M's `_address_shift_positions`).
   - `tests/test_milestone_p_jvm.py` imports `ExecutionTraceHarness` from `tests/execution_trace_harness.py` (N) and exercises `content_aware=True` (L).
   - `tests/test_milestone_p_roundtrip_audit.py` tests both isolated parser/validator fixes (`parser.py`, `validator.py`) and entangled M/P modules (`semantics.py`, `expression.py`, `dataflow.py`, `structured_ir.py`, `structurer.py`).
3. **Shared test runner & handoffs**: `run_tests.py` adds 4 adjacent lines (`l`, `m`, `n`, `p`).
4. Manual hunk splitting (`git add -p`) across 12 mirrored files risks breaking `mlog/` ↔ `src/` byte-identical parity and creating untested intermediate states.

### Recommended Commit Sequence (4 Safe Whole-File Commits — Zero `git add -p`)

| # | Commit | Files | Dependencies | Required Tests | Independent Revert? |
| --- | --- | ---: | --- | --- | --- |
| **1** | **Milestone L — Scope-aware `content_aware` & AST dispatch** | **11** | `HEAD` only (imports pre-existing `get_instruction_dest_vars` / `get_instruction_read_vars` from `semantics.py`) | `test_milestone_l_scope.py`, `test_milestone_l_jvm.py`, `decompiler` mirror diff | Yes, standalone (note: `test_milestone_l_jvm` registers in `run_tests.py` in Commit 3; tests pass standalone in Commit 1) |
| **2** | **Milestone N (infra) — JVM execution trace harness** | **4** | `HEAD` only (`MindustryHarness.java`, `mindustry_validator.py` pair, `tests/execution_trace_harness.py`) | `test_harness_classpath.py`, `mindustry_validator.py` mirror diff | Yes, standalone (revert Commit 3 first if Commit 3 is already applied) |
| **3** | **Milestones M, N & P — Semantic fidelity, loop/address-shift, parser/literal & round-trip fixes** | **26** | Commit 1 (L `content_aware=True` corpus tests) + Commit 2 (`ExecutionTraceHarness` imported by N & P JVM tests) | `run_tests.py --all`, mirror diffs, `test_agent_memory.py` | Reverting Commit 3 leaves L + trace harness intact and cleanly reverts M/N/P behavior & runner registrations |
| **4** | **Milestone Q — Integration review & updated handoffs** | **3** | Commit 3 | `test_agent_memory.py`, `git diff --check` | Yes, docs-only |

*(Total: `11 + 4 + 26 + 3 = 44` files — every modified and untracked file mapped exactly once. Alternative **Option B**: squash all 44 files into a single `L–Q` commit if the user prefers minimal history over separating L and the trace harness.)*

---

## 3. Q3 — Integration Consistency Findings

### Verified Green (No Integration Defects Found)

- **Decompiler mirror (`mlog/decompiler/` ↔ `src/decompiler/`)**: `0` diffs (byte-identical).
- **Validator mirrors (`mlog/validator.py` ↔ `src/validator.py`, `mlog/mindustry_validator.py` ↔ `src/mindustry_validator.py`)**: `0` diffs (byte-identical).
- **Full `mlog/` ↔ `src/` comparison**: only expected package wrapper differences (`__init__.py`, `__init__.pyi`, `__main__.py`, `mlog.py`, `mlog.pyi`, `py.typed`), none modified.
- **Trace harness compatibility**: `MindustryHarness.java` (`--trace` / `TRACE`), `_parse_trace_output()` / `trace_with_mindustry()`, and `ExecutionTraceHarness` integrate cleanly with automatic `RUN`-prefix fallback; verified by `test_harness_classpath.py` (compiles `MindustryHarness.java` cleanly) and `test_milestone_n_jvm.py`.
- **Test runner registration**: `run_tests.py` registers all 4 new JVM modules (`test_milestone_l_jvm`, `test_milestone_m_jvm`, `test_milestone_n_jvm`, `test_milestone_p_jvm`) in `JVM_TEST_MODULES`.
- **`SourceMap`, Public API & CLI compatibility**: `compile_py(..., optimize=False)`, `decompile`, `decompile_with_source_map`, `SourceMap.{to_dict,from_dict,missing_addresses}`, and `python3 -m mlog --help` (`compile`, `decompile`, `analyze`, `validate`) all work cleanly with unchanged signatures.
- **Documentation consistency**: `MILESTONE_L`, `M`, `N`, and `P` reports all consistently record baseline `beacb58c97506ac2d7508261e9238beef5452010`, `optimize=False`, `AGENTS.md` unchanged, and ADR-003 recursion / unknown-opcode / rotated-loop / `large_compiler_program.mlog` parameter-order limitations.

### Non-Blocking Observations (No Code Changes Recommended)

1. **`tools/harness/MindustryHarness.java` minor duplication**: New helper `appendObservableCoreState()` (lines 360–400) is used only in `traceMode` (line 953); the pre-existing final-state dump block (lines ~994–1028) still prints `MEM_SLOT:`/`TEXT_BUFFER_B64:`/`DISPLAY_COMMANDS:`/`BOUND_UNIT:` inline. Safe and behaviorally identical; optional future cleanup.
2. **Pre-existing duplicate helper `is_python_keyword()`**: Present at both `src/decompiler/structured_ir.py:14` and `src/decompiler/dataflow.py:12` since before `HEAD` (verified via `git show HEAD:...`). Not introduced by L–P.
3. **Partial test-coverage overlap across corpus JVM tests**:
   - `test_milestone_m_jvm.py::test_corpus_full_differential_parity_jvm` checks **final-state** parity (`30 × 2 = 60` runs).
   - `test_milestone_n_jvm.py::test_n2_corpus_execution_trace_differential_jvm` checks **trace-level** parity with `content_aware=False` (`30` runs).
   - `test_milestone_p_jvm.py::test_p_corpus_content_aware_execution_trace_differential_jvm` checks **trace-level** parity with `content_aware=True` (`30` runs).
   - N and P are complementary (`content_aware=False` vs `True`). M's final-state corpus loop is largely subsumed by N + P's stronger trace checks, but all tests remain intact per the strict rule not to remove or weaken tests.
4. **Placeholder text resolved in handoffs**: Prior `docs/HANDOFF.md` and `.agents/memory/handoff.md` still held a pre-run note for post-documentation checks; updated in Milestone Q with concrete verified counts.

---

## 4. Q4 — Regression & Verification Results

### 4.1 Code-Change Timestamp Audit

Latest modification timestamp across all source, harness, runner, and test files is **`2026-12-23 13:10:12 +0700`** (`tests/test_milestone_p_jvm.py`), strictly **before** the verified Milestone P full-suite runs and Milestone P documentation writes (`2026-12-23 14:36:25 +0700`). Milestone Q made **zero** code or test modifications.

Therefore, the existing verified full-suite results remain valid, and re-running the full ~16-minute `--all` suite was **not** required. Instead, Milestone Q re-ran all targeted L/M/N/P pure-Python, JVM, memory, harness, and mirror checks to verify integration directly.

### 4.2 Verified Results

| Check | Result | Notes |
| --- | :---: | --- |
| Mirror checks (`decompiler/`, `validator.py`, `mindustry_validator.py`) | **Pass** | `0` diffs on all mirrored files |
| `git diff --check` | **Pass** | Exit `0`, no whitespace/conflict issues |
| `tests/test_agent_memory.py` + `tests/test_harness_classpath.py` | **28 / 28 Pass** | `0.674s` (includes compiling `MindustryHarness.java`) |
| `tests/test_milestone_{l_scope,m_decompiler_fidelity,n_execution_fidelity,p_roundtrip_audit}.py` | **46 / 46 Pass** | `8.548s` |
| `tests/test_milestone_{l,m,n,p}_jvm.py` | **14 / 14 Pass** | `107.399s` (`v160.7` JVM, incl. M/N/P corpus checks) |
| **Milestone Q targeted total** | **88 / 88 Pass** | `0` failures, `0` errors, `0` skipped |
| Prior verified `python3 run_tests.py --fast` (no code changes since) | **1440 / 1440 Pass** | `136.30s`, `0` skipped/failures/errors |
| Prior verified `python3 run_tests.py --jvm` (no code changes since) | **717 / 717 Pass** | `719.72s`, `0` skipped/failures/errors |
| Prior verified `python3 run_tests.py --all` (no code changes since) | **2157 / 2157 Pass** | `957.12s`, `0` skipped/failures/errors |

---

## 5. Q5 — Exact Commit Sequence, File Lists & Suggested Messages

> **Status**: Not executed. Do **not** stage, commit, or push until explicitly authorized by the user.

### Commit 1 — Milestone L (11 files)
- **Message**:
  ```
  feat(decompiler): make content shadowing scope-aware and optimize AST visitor dispatch

  Milestone L scopes is_content_shadowed() per function/module with a conservative
  global-read guard, applies content_aware_render_context(False) inside shadowed
  FunctionDef bodies in both FunctionDef.to_python() and SourceMapEmitter, fixes
  module branch and comprehension walrus scoping in _DSLSymbolASTVisitor, and
  replaces generic ast.NodeVisitor reflection with a direct _AST_DISPATCH table.
  ```
- **Files**:
  - `mlog/decompiler/content_resolver.py`, `src/decompiler/content_resolver.py`
  - `mlog/decompiler/dsl_symbols.py`, `src/decompiler/dsl_symbols.py`
  - `mlog/decompiler/function_ir.py`, `src/decompiler/function_ir.py`
  - `mlog/decompiler/sourcemap.py`, `src/decompiler/sourcemap.py`
  - `tests/test_milestone_l_scope.py`, `tests/test_milestone_l_jvm.py`
  - `docs/MILESTONE_L_DECOMPILER_SCOPE.md`

### Commit 2 — Milestone N Trace Harness Infrastructure (4 files)
- **Message**:
  ```
  test(harness): add Mindustry execution TRACE mode and ExecutionTraceHarness

  Adds --trace and daemon TRACE support to MindustryHarness.java,
  trace_with_mindustry()/_parse_trace_output() to mindustry_validator.py, and
  the reusable tests/execution_trace_harness.py helper with RUN-prefix fallback.
  ```
- **Files**:
  - `tools/harness/MindustryHarness.java`
  - `mlog/mindustry_validator.py`, `src/mindustry_validator.py`
  - `tests/execution_trace_harness.py`

### Commit 3 — Milestones M, N & P Fixes, Tests & Runner (26 files)
- **Message**:
  ```
  fix(decompiler): harden semantic fidelity, loop/address-shift safety, and round-trip parsing

  Integrates Milestones M, N, and P across the synchronized mlog/ and src/
  decompiler, parser, and validator modules:
  - Precedence, chained comparisons, string unescaping, color/keyword/hyphen handling,
    and float emod folding guards.
  - Mindustry numeric literal bounds (parse_mlog_int/parse_mlog_float), complex pow
    and 64-bit bitwise guards, @counter op preservation, and ulocate/message fallbacks.
  - Loop pre_instrs overwrite safety, guarded rotated for-else exit detection,
    non-return @counter write protection, _address_shift_positions tracking,
    preamble-gap fallback, and Convention 3 removal.
  - Explicit MlogParseError/ValidationError on unquoted ';' and select condition checks.
  - Full M/N/P pure-Python and Mindustry v160.7 JVM regression suites registered in
    run_tests.py alongside milestone reports.
  ```
- **Files**:
  - `mlog/decompiler/semantics.py`, `src/decompiler/semantics.py`
  - `mlog/decompiler/expression.py`, `src/decompiler/expression.py`
  - `mlog/decompiler/dataflow.py`, `src/decompiler/dataflow.py`
  - `mlog/decompiler/structured_ir.py`, `src/decompiler/structured_ir.py`
  - `mlog/decompiler/function_analyzer.py`, `src/decompiler/function_analyzer.py`
  - `mlog/decompiler/structurer.py`, `src/decompiler/structurer.py`
  - `mlog/decompiler/parser.py`, `src/decompiler/parser.py`
  - `mlog/validator.py`, `src/validator.py`
  - `run_tests.py`
  - `tests/test_milestone_m_decompiler_fidelity.py`, `tests/test_milestone_m_jvm.py`
  - `tests/test_milestone_n_execution_fidelity.py`, `tests/test_milestone_n_jvm.py`
  - `tests/test_milestone_p_roundtrip_audit.py`, `tests/test_milestone_p_jvm.py`
  - `docs/MILESTONE_M_DECOMPILER_FIDELITY.md`, `docs/MILESTONE_N_EXECUTION_FIDELITY.md`, `docs/MILESTONE_P_ROUNDTRIP_AUDIT.md`

### Commit 4 — Milestone Q Integration Review & Handoffs (3 files)
- **Message**:
  ```
  docs(handoff): add Milestone Q L-P integration review and update handoffs
  ```
- **Files**:
  - `docs/MILESTONE_Q_INTEGRATION_REVIEW.md`
  - `docs/HANDOFF.md`
  - `.agents/memory/handoff.md`

### Expected Resulting History

```
<new> docs(handoff): add Milestone Q L-P integration review and update handoffs
<new> fix(decompiler): harden semantic fidelity, loop/address-shift safety, and round-trip parsing
<new> test(harness): add Mindustry execution TRACE mode and ExecutionTraceHarness
<new> feat(decompiler): make content shadowing scope-aware and optimize AST visitor dispatch
beacb58 Complete compiler correctness and optimizer milestones G-K
```

### Files Intentionally Outside Commits
- None (no unrelated user files, generated artifacts, or temporary files exist in the working tree; `AGENTS.md` is unmodified).

---

## 6. Remaining Risks & Limitations

- **Known decompiler/compiler limitations (unchanged)**:
  1. Recovered function parameter named `raw` shadowing `raw("@...")` raises `CompileError`.
  2. ADR-003 recursion rejection (`recursive_factorial.mlog`, `recursion.mlog`).
  3. Unknown opcodes & unquoted `;` explicitly rejected by `MlogParser`.
  4. Non-1:1 step/tick counts on rotated `while` loops and 7 commutative `(a, b)` vs `(b, a)` intermediate checkpoints in `large_compiler_program.mlog`.
- **Commit-boundary caveat**: In Commit 1 alone, `tests/test_milestone_l_jvm.py` is not yet listed in `JVM_TEST_MODULES` until Commit 3 (it still executes standalone via `unittest`).
