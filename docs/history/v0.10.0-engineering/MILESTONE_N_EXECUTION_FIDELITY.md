# Milestone N — Execution Trace & Tick-Level Semantic Fidelity

- **Date**: 2026-12-22
- **Target Engine**: Mindustry v8 (`v160.7`)
- **Starting HEAD**: `beacb58c97506ac2d7508261e9238beef5452010` (`main`, tracking `origin/main`, with uncommitted Milestone L and Milestone M changes preserved)
- **Status**: Complete and verified locally against Mindustry `v160.7` (uncommitted, awaiting review/commit authorization)

---

## 1. Executive Summary & Scope

Milestone N audited execution-level and tick/step-level semantic fidelity across `mlog -> decompile -> ast.parse -> compile_py(..., allow_functions=True, optimize=False, validate=True)` on the real Mindustry `v160.7` JVM (`LExecutor` via `MindustryHarness`).

Key deliverables:

1. **N1 — Execution Trace Differential Harness**:
   - Added `TRACE` command (`--trace` CLI flag and daemon `TRACE <maxSteps> <procType> <b64>`) to [`tools/harness/MindustryHarness.java`](../../../tools/harness/MindustryHarness.java) and `trace_with_mindustry()` / `_parse_trace_output()` to [`src/mindustry_validator.py`](../../../src/mindustry_validator.py) (byte-identical mirror [`mlog/mindustry_validator.py`](../../../mlog/mindustry_validator.py)).
   - Added reusable [`tests/execution_trace_harness.py`](../../../tests/execution_trace_harness.py) (`ExecutionTraceHarness`, `ExecutionTrace`, `ObservableSnapshot`, `TraceComparisonResult`) with automatic fallback to step-prefix `run_with_mindustry(..., max_steps=k)` runs when an older harness binary lacks `TRACE`.
2. **N2 — Loop Execution Fidelity Audit & Fixes**:
   - Audited `while` loops, rotated post-test transformations, nested loops, header side effects, conditional latch exits, `break`/`continue`, `while ... else`, `for ... else`, and multi-exit / multi-backedge loops.
   - Discovered and fixed **3 concrete semantic defects** in [`src/decompiler/structurer.py`](../../../src/decompiler/structurer.py) (byte-identical mirror [`mlog/decompiler/structurer.py`](../../../mlog/decompiler/structurer.py)) without modifying production compiler semantics or `optimize=False` defaults.
3. **N3 — Unknown Opcode Robustness Audit**:
   - Audited `MlogParser` (`src/decompiler/parser.py`) and `OPCODE_ARG_COUNTS` (`src/validator.py`).
   - Confirmed that unknown opcodes cannot be preserved safely without an argument/control-flow schema under MLOG's line-based DSL and validation contracts; retained explicit line-accurate `MlogParseError` behavior and added dedicated regression tests.
4. **N4 — Regression & Differential Verification**:
   - Added [`tests/test_milestone_n_execution_fidelity.py`](../../../tests/test_milestone_n_execution_fidelity.py) (11 pure-Python tests) and [`tests/test_milestone_n_jvm.py`](../../../tests/test_milestone_n_jvm.py) (5 JVM differential trace test methods covering all reproducers and all 30 non-recursive corpus files; registered in [`run_tests.py`](../../../run_tests.py)).

---

## 2. N1: Equivalent Checkpoints & Harness Design

Raw instruction step counts and scheduler ticks are **not** directly comparable across valid structural transformations (for example, unrotated `while` loops recompile into Mindustry's canonical guarded post-test form per Milestone E/P8, reducing instruction steps and ticks without altering program behavior).

`ExecutionTraceHarness` defines two equivalent-checkpoint projections over execution traces:

1. **Stuttering-Invariant Observable State Checkpoints (`observable_checkpoints`)**:
   - Captures `(vars, memory, text_buffer, messages, displays, graphics_buffer_size, bound_unit)` after each executed instruction, filtering out compiler temporaries (`__*`, `___*`, `tmp_val_*`) and internal `@*` registers.
   - Collapses consecutive identical snapshots (arising from `jump`, `noop`, or temporary calculations).
   - Equivalent programs that perform the same user-observable variable updates and I/O effects in the same order share identical `observable_checkpoints` sequences even when instruction counts and tick counts differ.
2. **I/O & Memory Checkpoints (`io_checkpoints`)**:
   - Captures transitions in `(memory, text_buffer, messages, displays, graphics_buffer_size, bound_unit)`.
   - Remains invariant even when local scalar setup order differs (such as commutative function parameter assignment ordering in `large_compiler_program.mlog`).

### Documented Trace Harness Limitations

- `MindustryHarness` omits `@*` registers from `VAR:` dumps; raw PC values are recorded in `TRACE_STEP:<step>:<ticks>:<pc_before>:<pc_after>` via `TRACE` mode, while `RUN`-prefix fallback does not expose per-step PCs.
- Step-prefix `RUN` fallback requires `O(S)` world resets for `S` steps; `TRACE` mode reduces this to `O(1)` (`~29s` total for full 1,000-step differential traces across all 30 non-recursive corpus files).
- Single-use non-temporary alias inlining (`DataflowTransformer`) or commutative parameter setup (`(a, b)` vs. `(b, a)` in `large_compiler_program.mlog`) can alter intermediate scalar assignment checkpoints while preserving `io_checkpoints`, final state, and `halted` status.

---

## 3. N2: Confirmed Defects, Minimal Reproducers & Fixes

### Defect 1: Pattern A `pre_instrs` partial temp inlining & intervening overwrites (`structurer.py`)

- **Root Cause**: When a loop header contained multiple pre-instructions `pre_instrs` before the header exit jump (`has_exit_jump=True`) and one temporary was inlined into `cond_expr` while another instruction remained in `unhandled_pre_nodes`, `CFGStructurer._structure_range()` took the `else:` (`while True:` + `break_node`) branch and rebuilt `break_node` from raw `header_instr`—dropping the tentatively inlined temporary computation and leaving `tmp_val_0` undefined (`null` / `0`). In addition, `pre_instrs` did not check whether a later instruction in `pre_instrs` overwrote a variable read by an earlier inlined temporary, nor exclude `op rand`.
- **Reproducer A (`header_partial_inline`)**:
  ```mlog
  set a 0
  set x 0
  op add x x 1
  op add __tmp0 a 1
  jump 7 greaterThan __tmp0 3
  op add a a 1
  jump 2 always 0 0
  stop
  ```
  - **Before fix**: Original halted at `RUN_OK:21` (`3` ticks, `a=3.0, x=4.0, halted=True`). Round-trip emitted `if tmp_val_0 > 3: break` with `tmp_val_0` undefined, looping until step budget exhaustion (`RUN_OK:300`, `38` ticks, `a=74.0, x=75.0, halted=False`).
  - **After fix**: Both original and round-trip halt identically (`a=3.0, x=4.0, halted=True`, `9/9` matching observable checkpoints).
- **Reproducer B (`header_pre_instr_overwrite_loop`)**:
  ```mlog
  set a 0
  set sum 0
  op add __tmp0 a 1
  op add a a 1
  jump 7 greaterThan __tmp0 3
  op add sum sum a
  jump 2 always 0 0
  stop
  ```
  - **Before fix**: Infinite loop (`RUN_OK:300, halted=False, a=75.0, sum=2775.0`) vs. original (`RUN_OK:21, halted=True, a=4.0, sum=6.0`).
  - **After fix**: Preserves `tmp_val_0 = a + 1` before `a = a + 1`; matches original (`RUN_OK:21` vs `RUN_OK:22`, `a=4.0, sum=6.0, halted=True`, `9/9` observable checkpoints).
- **Reproducer C (`later_temp_write`)**:
  ```mlog
  set a 0
  op add __tmp0 __tmp1 1
  set __tmp1 1
  jump 6 equal __tmp0 __tmp1
  op add a a 1
  jump 1 always 0 0
  stop
  ```
  - **Fix**: Accumulated `later_pre_writes` across `reversed(pre_instrs)`, refused inlining across intervening writes or `op rand`, and when `unhandled_pre_nodes` is non-empty, emitted all `pre_instrs` in address order before `break_node` (letting Phase 3 `DataflowTransformer` inline only provably safe temporaries).

### Defect 2: Missing `_address_shift_positions` for `if cond: break`, `if cond: continue`, `if cond: end()`, and `True`/`False` loop guards (`structurer.py`)

- **Root Cause**: Pattern C structures a 1-instruction conditional jump (`jump T cond ...`) into `if cond: break` / `if cond: continue` / `if cond: end()`, which `compile_py(..., optimize=False)` lowers into 2 instructions (`jump !cond; jump T`/`end`), shifting all subsequent instruction addresses by `+1`. Likewise, guarded/header-exit loops with constant `True`/`False` conditions omit the guard jump on recompilation (`-1` shift). Because `_address_shift_positions` was not updated at these sites, `_has_unsafe_address_shift()` failed to protect downstream `UnstructuredNode` raw jumps.
- **Reproducers (`cond_break_shifts_unstructured_jump`, `cond_continue_shift`, `cond_end_shift`)**:
  - Original JVM: `res = "null"`, `after = 20.0`, `halted = True`.
  - **Before fix**: Raw `jump(10, "equal", x, 1)` / `jump(9, ...)` / `jump(7, ...)` landed on `set res 10` instead of `set after 20` (`res = 10.0`).
  - **After fix**: All three record `curr_addr` in `_address_shift_positions`, triggering clean `UnstructuredNode` preservation (`res = "null"`, `after = 20.0`, identical `observable_checkpoints`).

### Defect 3: Guarded rotated loops (`Pattern A0`) ignored multi-exit gaps past `latch + 1` (`structurer.py`)

- **Root Cause**: `_match_guarded_rotated_loop()` (`Pattern A0`) only checked `loop.exit_address > loop.max_body_address + 1` and did not scan `loop.blocks` for internal `break` jumps targeting `(loop.max_body_address + 1, n_instructions)` outside enclosing `outer_targets` (such as guarded `for i in range(n): ... break ... else: ...` and guarded `while ... else: ...`). It emitted a structured `WhileNode` enclosing a raw `jump(end_addr, "always", 0, 0)` targeting *past* the `else` body, breaking whenever any instruction shift occurred before or inside the loop. Additionally, Pattern A's `raw_stop` was not clamped to `stop_address`.
- **Reproducer (`cond_break_before_guarded_for_else`)**:
  - Preceded by `if k == 1: break`, `while i < n:` shifted `set found 99` (`else`) onto address `15`, so `jump(15, "always", 0, 0)` executed `found = 99` instead of skipping it (`found = 99.0` vs. expected `2.0`).
- **Fix**: Extracted shared `_find_loop_max_gap_exit(loop, loop_stack)` helper used by both `Pattern A0` and `Pattern A`; when `max_gap_exit > loop.max_body_address + 1`, emit `[curr_addr, min(max_gap_exit, stop_address, n_instructions))` as `UnstructuredNode` and advance `curr_addr` safely without overshooting `stop_address`.

---

## 4. N3: Unknown Opcode Robustness Audit

Inspected `MlogParser` ([`src/decompiler/parser.py`](../../../src/decompiler/parser.py)) and `OPCODE_ARG_COUNTS` ([`src/validator.py`](../../../src/validator.py)):

- **Line isolation**: `MlogParser.parse()` splits normalized text line-by-line and tokenizes each line independently (`tokenize_mlog_line_with_loc`), so an unknown opcode or wrong argument count fails immediately at its exact `SourceLocation` and never consumes subsequent instructions as arguments.
- **Why schema-less preservation is unsafe**:
  1. `get_argument_semantic_role()` and `get_instruction_dest_vars()` require SSOT schemas (`INTRINSIC_DEFINITIONS`, `OPCODE_ARG_COUNTS`). Without a schema, destination variables are omitted from `defined_variables`, hardware blocks/enums are misclassified as `OPERAND` identifiers, and `DataflowTransformer` cannot track overwrites.
  2. `CFGBuilder` cannot determine whether an unknown opcode branches, halts (`can_fallthrough`), or mutates `@counter`.
  3. `instruction_to_python()` renders unknown opcodes as `op_name(arg0, ...)`, which fails `src/parser.py` DSL validation, while `MlogValidator` and Mindustry `v160.7` `LAssembler` reject unknown opcodes anyway.
- **Outcome**: Retained explicit `MlogParseError` rejection in `MlogParser` without weakening validation or guessing argument counts, and added regression tests verifying line-isolated rejection.

---

## 5. Verification Evidence

### 5.1 Pre-Documentation Full-Suite Runs (after final code edit)

- `python3 run_tests.py --fast` -> **Pass** (`1430/1430`, `0` skipped, `0` failures, `0` errors, `411.76s`)
- `python3 run_tests.py --jvm` -> **Pass** (`714/714`, `0` skipped, `0` failures, `0` errors, `1043.19s`)
- `python3 run_tests.py --all` -> **Pass** (`2144/2144`, `0` skipped, `0` failures, `0` errors, `1386.39s`)
- **Corpus Trace Parity (`test_n2_corpus_execution_trace_differential_jvm`)**:
  - `29/30` non-recursive corpus files match **100%** on stuttering-invariant `observable_checkpoints`, `io_checkpoints`, final state, and `halted` status (up to `1000` steps).
  - `1/30` (`large_compiler_program.mlog`) matches **100%** on `io_checkpoints` (`1/1`), final state, `halted=True`, and checkpoint count (`153/153`), differing only on 7 intermediate call-site parameter-setup checkpoints due to documented commutative `(a, b)` vs. `(b, a)` assignment order.
  - `2/32` recursive corpus files (`recursive_factorial.mlog`, `recursion.mlog`) remain rejected at compile time per ADR-003.

### 5.2 Post-Documentation Verification

*(See `.agents/memory/handoff.md` and final report for the post-documentation verification commands run immediately after writing documentation files.)*

---

## 6. Remaining Limitations & Git State

- **Non-1:1 Step/Tick Counts on Rotated Loops**: Unrotated `while` loops still recompile into guarded post-test loops with fewer steps/ticks while preserving `observable_checkpoints` and final observable state.
- **ADR-003 Recursion Rejection**: Recursive user functions raise `CompileError` on recompilation until a software call stack is designed.
- **Unknown Opcodes**: Rejected explicitly with `MlogParseError` by `MlogParser` (documented contract).
- **Git State**: All Milestone L, M, and N changes remain uncommitted on `main` (`HEAD` at `beacb58c97506ac2d7508261e9238beef5452010`), awaiting user review and explicit authorization before staging, committing, or pushing.
