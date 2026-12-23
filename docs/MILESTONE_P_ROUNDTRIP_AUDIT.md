# Milestone P — Full Decompiler Round-Trip Audit

- **Date**: 2026-12-23
- **Target Engine**: Mindustry v8 (`v160.7`)
- **Starting HEAD**: `beacb58c97506ac2d7508261e9238beef5452010` (`main`, tracking `origin/main`, with uncommitted Milestone L, M, and N changes preserved)
- **Status**: Complete and verified against Mindustry `v160.7` (uncommitted, awaiting review/commit authorization)

---

## 1. Executive Summary & Audit Scope

Milestone P performed an end-to-end round-trip audit across the full pipeline:

`Original MLOG -> MlogParser -> Decompiler -> Python AST -> compile_py(allow_functions=True, optimize=False, validate=True) -> Mindustry v160.7 JVM`

The audit inventoried the 32-file corpus and existing test coverage (P1), ran differential execution-trace verification across both `content_aware=False` and `content_aware=True` modes (P2), audited CFG structuring and `UnstructuredNode` / `SourceMap` fallback integrity (P3), revisited parser and validator error contracts (P4), and resolved **6 defect families** (across parser/validator hang prevention & `select` validation, Mindustry numeric literal bounds, power-base parenthesization, constant-folding & bitwise/`@counter` safety, `ulocate`/`message` destination handling, and address-shift protection) without altering compiler semantics, weakening `_has_unsafe_address_shift()`, changing the `optimize=False` default, or modifying `AGENTS.md`.

---

## 2. P1 — Corpus Inventory & Coverage Matrix

### 2.1 Corpus Profile (32 `.mlog` files)

- **Structured corpus (`23/32` files, `is_fully_structured=True`)**: `compiler_generated/` (`6/6`, including `recursive_factorial.mlog`), `control_flow/` (`4/5`), `functions/` (`4/4`, including `recursion.mlog`), `handwritten/` (`4/5`), and `mindustry_api/` (`5/5`).
- **Unstructured fallback corpus (`9/32` files, `is_fully_structured=False`)**: `short_circuit_ladder.mlog`, `base_manager_120.mlog`, and all `7/7` files in `pathological/`.
- **Recompilable (`30/32`)**: `2` recursive corpus programs (`recursive_factorial.mlog`, `recursion.mlog`) intentionally raise `CompileError` per ADR-003.
- **Total pure-Python tests**: `1,440` (including `10` new Milestone P pure-Python tests).
- **Total JVM tests**: `717` (including `3` new Milestone P JVM test methods covering `30` `content_aware=True` corpus traces and `21` edge-case/program round-trips).

### 2.2 P1 Coverage Matrix

| Category | Existing Coverage (Pre-P) | Gaps / Weakly Covered Cases Found in P1 | Milestone P Action & Coverage | Risk Level |
| --- | --- | --- | --- | --- |
| 1. Nested & irreducible CFG | `irreducible_cfgs.mlog`, `spaghetti_goto.mlog`, `nested_while_breaks.mlog`, `loop_in_if_in_loop.mlog`, Milestone M/N loop-exit & `for...else` tests | `IfNode` with dropped redundant jump (`curr_addr == stop_address - 1`) or constant `IfNode` (`if True:`/`if False:`) before `UnstructuredNode` raw jumps | Fixed `_address_shift_positions` recording in `structurer.py`; verified via `test_p_address_shift_and_counter_fallbacks_jvm` | Low (mitigated) |
| 2. Multiple entry/exit points & backedges | `base_manager_120.mlog`, `test_milestone_m_jvm.py`, `test_milestone_n_jvm.py` (multi-exit `for...else`, do-while multiple backedges) | `target == stop_address and curr_addr == stop_address - 1` inside epilogue/then-branch shifting downstream jumps | Fixed shift tracking at lines 1356 & 1425 of `structurer.py`; verified on JVM | Low (mitigated) |
| 3. Cross-jumps & computed `@counter` | `computed_jump_counter.mlog`, `test_p7_remediation_jvm.py`, `test_source_mapping.py` | Structured `op add @counter @counter 1` split into `set("@counter", ...)` (`+1` shift); non-return `@counter` writes after address shifts | Guarded `dest.startswith("@")` in `dataflow.py`; added `_has_non_return_counter_write()` protection in `structurer.py`; verified on JVM | Low (mitigated) |
| 4. Raw MLOG & unusual operands | `test_milestone_m_decompiler_fidelity.py` (colors, keywords, hyphens), `test_p7_remediation.py` (`@` registers) | `inf`/`nan`/`NaN`/`1_000`/`1e999`, 65-bit ints (`99999999999999999999`), negative `ConstantExpr` base on `**`, complex `(-2) ** 0.5`, `1 << 63` / `1 << 64` / float bitwise, `;` separator hang | Fixed `parse_mlog_int`/`parse_mlog_float` in `semantics.py`, `BinaryExpr("**")` in `expression.py`, `fold_constants` & bitwise lowering in `dataflow.py`, `;` & `select` checks in `parser.py`/`validator.py` | Low (mitigated) |
| 5. Function boundaries, early returns & calling conventions | `multi_func_math.mlog`, `nested_calls.mlog`, `func_with_loop.mlog`, `large_compiler_program.mlog`, `test_milestone_m_jvm.py` (preamble gap, terminal `stop`) | Early return inside loop across multiple calls, void early return, `entry_address=1` function with `if ...: pass` shift before `UnstructuredNode`, parameter named `raw` shadowing `raw()` | Verified early returns & `entry_address=1` shift fallback on JVM; documented `def f(raw): ... raw("@unit")` compiler restriction | Low–Medium |
| 6. Memory, arrays & `content_aware` rendering | `memory_ops.mlog`, `test_milestone_l_jvm.py`, `test_milestone_m_jvm.py` (`content_aware=True` final state) | Full execution-trace (`ExecutionTraceHarness`) differential parity across all 30 non-recursive corpus files under `content_aware=True`; `LocalArray` & `BlockArray` round-trips | Added `test_p_corpus_content_aware_execution_trace_differential_jvm` (`30/30` pass) + `LocalArray`/`BlockArray` JVM trace tests | Low |
| 7. Python keywords, unusual identifiers & string literals | `test_milestone_m_decompiler_fidelity.py` (`select`, `read`, `sensor`, `getlink`, `lookup`, escapes), `test_p7_remediation.py` | `ulocate` (`ore`/`building`/`spawn`/`damaged`) with keyword/hyphen targets (`SyntaxError`); `message` with keyword/hyphen `out_success` dropping target to `@wait` | Fixed `ulocate` and `message` destination formatting in `structured_ir.py`; verified on standard & World Processor JVM | Low (mitigated) |
| 8. `UnstructuredNode` fallback | `9` corpus files, `test_milestone_m_*`, `test_milestone_n_*` | Mixed structured+unstructured regions with constant `IfNode` or dropped jump at `stop_address - 1` | Covered by `test_dropped_uncond_jump_and_constant_if_and_counter_protect_unstructured_jumps` | Low |
| 9. `SourceMap` across structured & unstructured regions | `test_source_mapping.py`, `test_milestone_h_sourcemap.py`, `test_corpus_hardening.py` | Empty / comments-only MLOG, mixed function + unstructured + `@counter` under `content_aware × debug` with JSON round-trip | Verified `missing_addresses(n, include_coarse=True) == []` and `decompile == decompile_with_source_map` across all new cases | Low |

---

## 3. Confirmed Defects & Fixes (P2 / P3 / P4)

### P-1: Infinite loop on unquoted `;` in `MlogParser` & `MlogValidator`, plus missing `select` condition validation
- **Files**: `src/decompiler/parser.py`, `src/validator.py` (mirrors `mlog/decompiler/parser.py`, `mlog/validator.py`)
- **Root Cause**: `tokenize_mlog_line_with_loc()` and `tokenize_mlog_line()` stopped scanning non-quoted tokens at `";"`, emitted `""`, and never advanced index `i`, causing an infinite loop on inputs such as `set a 1; set b 2` or `;`. Additionally, `MlogParser.parse()` did not validate `select` condition tokens against `VALID_CONDITION_OPS` (unlike `MlogValidator`).
- **Fix**: Raise actionable `MlogParseError` / `ValidationError` on unquoted `;` outside comments/strings (preserving `;` inside string literals like `print "a;b"`), and validate `select` condition `args[1]` in `MlogParser.parse()`.

### P-2: Mindustry vs Python numeric literal mismatch (`inf`, `nan`, `1_000`, `1e999`, 65-bit integers)
- **Files**: `src/decompiler/semantics.py`, `src/decompiler/expression.py`, `src/decompiler/dataflow.py`, `src/decompiler/structured_ir.py`, `src/decompiler/function_analyzer.py` (and `mlog/decompiler/` mirrors)
- **Root Cause**: Python `float()` accepts `"inf"`, `"nan"`, `"Infinity"`, `"NaN"`, `"1_000"`, and overflowing `"1e999"` (`float("inf")` -> rendered as bare Python identifier `inf`), whereas Mindustry `v160.7` treats `inf`/`nan`/`1_000` as variable names and `1e999` as `0.0` at runtime. Furthermore, integer tokens outside signed 64-bit bounds (`99999999999999999999`) emitted Python `int` literals rejected by `compile_py`.
- **Fix**: Added `parse_mlog_int()` (enforcing signed 64-bit bounds) and `parse_mlog_float()` (rejecting `"_"` and non-finite `float`s) in `semantics.py` and used them consistently across `is_numeric_literal()`, `parse_operand_to_expr()`, `semantic_argument_to_expr()`, `is_zero_operand()`, and `is_special_register()`.

### P-3: Missing parentheses on negative `ConstantExpr` base of `**`
- **Files**: `src/decompiler/expression.py` (`mlog/decompiler/expression.py`)
- **Root Cause**: `BinaryExpr.to_python()` parenthesized `UnaryExpr` on the left of `**` (Milestone M), but not `ConstantExpr(-2)` (`op pow res -2 n` emitted `res = -2 ** n` -> `-4.0` instead of `4.0`).
- **Fix**: Parenthesize negative numeric `ConstantExpr` left operands of `**`.

### P-4: `DataflowTransformer` complex `pow` crash, 64-bit bitwise/shift overflow, and `@counter` `op` splitting
- **Files**: `src/decompiler/dataflow.py` (`mlog/decompiler/dataflow.py`)
- **Root Cause**:
  1. `fold_constants()` evaluated `(-2) ** 0.5` to `complex`, crashing `math.isnan(res)` (`TypeError`).
  2. `fold_constants()` folded `1 << 63` / `1 << 64` and integer ops outside `[-2**63, 2**63 - 1]`, and `_convert_instructions_in_list()` lowered float/`>=64`/negative bitwise `op`s (`op shl res 1 64`, `op and r1 1.5 3`, `op not r3 1.5 0`) to Python operators rejected by `compile_py`.
  3. `_convert_instructions_in_list()` converted `op add @counter @counter 1` into `AssignNode("@counter", ...)` -> `set("@counter", raw("@counter") + 1)`, splitting 1 instruction into 2 (`op add __tmp0 @counter 1; set @counter __tmp0`) and corrupting `@counter` offset jumps.
- **Fix**: Guarded `fold_constants()` against `complex` and out-of-range 64-bit integers (`0 <= v2 <= 62` for shifts), kept unsafe bitwise `op`s in `op(...)` call form, and skipped `AssignNode` conversion when `dest.startswith("@")`.

### P-5: `ulocate` invalid syntax and `message` dropped destination on keyword/non-identifier targets
- **Files**: `src/decompiler/structured_ir.py` (`mlog/decompiler/structured_ir.py`)
- **Root Cause**: `instruction_to_python()` emitted invalid tuple unpacking (`in, y, f, b = ulocate.ore(...)`) when a destination was a Python keyword or hyphenated identifier, and dropped `out_success` (`in` / `my-var` -> `@wait`) in `message`.
- **Fix**: Fall back to valid `ulocate(...)` call syntax (preserving temp slot `raw("__tmpN")` for `naming.py` parity) when any emitted `ulocate` target is not an assignable Python identifier, and emit `message(type_, duration, out_arg)` instead of dropping non-identifier `out_success`.

### P-6: Unrecorded address shifts and non-return `@counter` write protection
- **Files**: `src/decompiler/structurer.py` (`mlog/decompiler/structurer.py`)
- **Root Cause**: Dropping a redundant unconditional jump at `stop_address - 1` (lines 1356 and 1425) and constant-condition `IfNode` folding (`compile_py` defaults to `fold_constants=True` even with `optimize=False`) shifted downstream `UnstructuredNode` jump targets without updating `_address_shift_positions`. Regions with non-return `@counter` writes (e.g. `set @counter 5`) lacked `_has_unsafe_address_shift()` protection when no `jump`-based `UnstructuredNode` was present.
- **Fix**: Recorded `_address_shift_positions` at dropped `stop_address - 1` jumps and constant `IfNode` conditions, and added `_has_non_return_counter_write()` check inside `CFGStructurer.structure()` / `_has_unsafe_address_shift()`.

---

## 4. Differential JVM & Round-Trip Verification Results

### 4.1 Corpus Differential Trace Results (`v160.7`)
- **Syntax & `SourceMap` coverage**: `32 / 32` corpus files pass `ast.parse()`, `decompile == decompile_with_source_map`, and `missing_addresses(n, include_coarse=True) == []` across `content_aware ∈ {False, True}` × `debug ∈ {False, True}`.
- **Non-recursive JVM Execution Trace (`content_aware=False` in Milestone N; `content_aware=True` in Milestone P)**:
  - `29 / 30` non-recursive corpus files match **100%** on stuttering-invariant `observable_checkpoints`, `io_checkpoints`, final variables/memory/displays/messages/text_buffer/bound_unit, and `halted` status in **both** `content_aware=False` and `content_aware=True`.
  - `1 / 30` (`large_compiler_program.mlog`) matches **100%** on `io_checkpoints`, final state, `halted=True`, and checkpoint count (`153/153`), differing only on 7 intermediate call-site parameter-setup checkpoints due to commutative `(a, b)` vs. `(b, a)` assignment ordering.
  - `2 / 32` (`recursive_factorial.mlog`, `recursion.mlog`) continue to raise documented `CompileError` per ADR-003.

### 4.2 Pre-Documentation Full Test Suites (after final code/test edit)
- `python3 run_tests.py --fast` -> **1440 / 1440 Passed** (`0` skipped, `0` failures, `0` errors, `136.30s`)
- `python3 run_tests.py --jvm` -> **717 / 717 Passed** (`0` skipped, `0` failures, `0` errors, `719.72s`)
- `python3 run_tests.py --all` -> **2157 / 2157 Passed** (`0` skipped, `0` failures, `0` errors, `957.12s`)

*(Post-documentation verification results are recorded in `docs/HANDOFF.md` and `.agents/memory/handoff.md`.)*

---

## 5. Unsupported Patterns, Limitations & Remaining Risks

1. **Function parameter named `raw` with `@` registers**: When a recovered function has a parameter named `raw` and its body references a bare `@` register requiring `raw("@unit")` (e.g., `def f(raw): x = raw("@unit")`), `compile_py` rejects the shadowed call (`cannot call parameter 'raw' as a function inside 'f'`).
2. **ADR-003 Recursion Rejection**: Recursive user functions decompile with full `SourceMap` coverage and raise `CompileError` at compile time until a software call stack exists.
3. **Unknown Opcodes & `;` Statement Separators in `MlogParser`**: Unknown opcodes, invalid `jump`/`select` conditions, and unquoted `;` statement separators fail explicitly with line-accurate `MlogParseError` rather than guessing schemas or re-indexing lines.
4. **Non-1:1 Step/Tick Counts on Rotated Loops & Alias Inlining**: Unrotated `while` loops recompile to guarded post-test loops with fewer steps/ticks while matching `observable_checkpoints`; single-use variable-alias inlining (`is_alias`) can remove an unreferenced intermediate variable name from `VAR:` dumps while preserving all downstream computations and I/O.
5. **Working-Tree State**: Uncommitted Milestone L, M, N, and P changes are preserved together on `main` (`HEAD` `beacb58c97506ac2d7508261e9238beef5452010`), awaiting explicit user review/commit authorization.
