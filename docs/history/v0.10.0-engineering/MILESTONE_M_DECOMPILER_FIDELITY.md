# Milestone M — Decompiler Semantic Fidelity & Robustness Audit

- **Date**: 2026-12-22
- **Target Engine**: Mindustry v8 (`v160.7`)
- **Starting HEAD**: `beacb58c97506ac2d7508261e9238beef5452010` (`main`, tracking `origin/main`, with uncommitted Milestone L changes preserved)
- **Status**: Complete and verified against Mindustry `v160.7`

---

## 1. Executive Summary & Scope

Milestone M conducted a systematic semantic-fidelity and fallback-robustness audit of the `mlog-py` decompiler pipeline (`parser.py` -> `cfg.py` -> `structurer.py` -> `dataflow.py` -> `naming.py` -> `function_analyzer.py` -> `sourcemap.py` -> `semantics.py` / `content_resolver.py` / `dsl_symbols.py`) against the real Mindustry `v160.7` JVM (`LExecutor` via `MindustryHarness`), prioritizing executable semantic preservation and safe `UnstructuredNode` fallbacks over speculative structuring.

The audit uncovered and fixed **11 concrete semantic, syntax, and provenance defects** across expression rendering, literal/identifier handling, CFG structuring, `UnstructuredNode` address preservation, and function recovery, while keeping `optimize=False` as the default, compiler semantics unchanged, intentional `UnstructuredNode` fallbacks intact, and `mlog/decompiler/` <-> `src/decompiler/` byte-for-byte synchronized.

---

## 2. M1 Baseline & Decompiler Pipeline Inventory

| Stage | Module(s) | Guarantees | Documented Limitations |
| --- | --- | --- | --- |
| Phase 1: Lexer & Parser | `parser.py`, `instruction.py` | Enforces `MAX_INSTRUCTIONS` (1000), `MAX_JUMPS` (500), `MAX_LINE_TOKENS` (16), `OPCODE_ARG_COUNTS`, `VALID_CONDITION_OPS`, and jump bounds `0..N` | Rejects unknown opcodes with `MlogParseError` (direct `MlogInstruction` IR retains unknown-opcode rendering fallback in `instruction_to_python`) |
| Phase 1: CFG | `cfg.py` | Splits leaders at `0`, jump targets, and post-jump/post-terminal instructions; supports region isolation (`excluded_ranges`, `call_jump_addresses`, `terminal_addresses`) | Dynamic `@counter` jumps are treated as opaque linear instructions rather than static CFG edges |
| Phase 2: Structuring | `structurer.py`, `structured_ir.py` | Iterative dominators, natural loops, guarded rotated `while` matching, `IfNode`/`elif`/`else`, deferred-else flattening/materialization, `end()` preservation, loop-exit gap fallback | Irreducible CFGs, dynamic `@counter` jumps, multi-level outer-loop jumps, and address-shifting mixed regions fall back to `UnstructuredNode` |
| Phase 3: Dataflow & Expr | `dataflow.py`, `expression.py`, `naming.py` | Single-use temp & alias collapsing in linear scopes (`is_fully_structured` only), loop-invariant safety, f-string recovery, `tmp_val_*` normalization | Multi-use/cross-block temps remain explicit assignments; non-linear scopes do not fold across branches |
| Phase 4: Functions | `function_analyzer.py`, `function_ir.py` | Link-register (`__ret_*` / `@counter`) and direct-jump call conventions, parameter & `__retval_*` recovery | Recursion rejected at compile time (ADR-003); mixed function+unstructured raw jumps fall back to whole-program `CFGStructurer` |
| Phase 4.5 / 5: SourceMap & Semantics | `sourcemap.py`, `semantics.py`, `content_resolver.py`, `dsl_symbols.py` | Bidirectional `SourceMap`, `debug=True` provenance, SSOT semantic role formatting, scope-aware `content_aware` resolution, lexical AST import synthesis | Coarse mappings (`FunctionDef`, `Preamble`) do not count toward statement-level coverage (`include_coarse=False`) |

---

## 3. Defects Discovered & Fixed (M2 / M3 / M4 / M5)

### 3.1 Expression & Literal Fidelity (`expression.py`, `dataflow.py`, `semantics.py`, `structured_ir.py`)

1. **`UnaryExpr("not", ...)` precedence & `**` over unary ops (`expression.py`)**
   - **Defect**: `UnaryExpr.precedence` returned `PREC_UNARY` (`80`) for all unary operators, including `not` (`PREC_LOGICAL_NOT = 20`). Expressions like `(not x) == 1`, `(not x) == (not y)`, and `(not x) + 5` rendered as `not x == 1` (wrong semantics), `not x == not y` (`SyntaxError`), or `not x + 5` (wrong semantics). Additionally, `(-x) ** 2` rendered as `-x ** 2` (`-(x ** 2)`).
   - **Fix**: Returned `PREC_LOGICAL_NOT` (`20`) when `UnaryExpr.op == "not"`, and parenthesized `UnaryExpr` left operands of `**` in `BinaryExpr.to_python()`.
2. **Chained comparison emission (`expression.py`)**
   - **Defect**: Nested comparisons such as `(a == b) == c` or `a < (b < c)` rendered without parentheses as `a == b == c` / `a < b < c`, which Python interprets as chained `and` comparisons (and `mlog-py` rejects at compile time).
   - **Fix**: Parenthesized left and right sub-expressions with `precedence <= self.precedence` when `BinaryExpr.op` is in `_COMPARISON_OPS`.
3. **String escape double-escaping (`expression.py`, `dataflow.py`)**
   - **Defect**: `parse_operand_to_expr()` and `semantic_argument_to_expr()` stripped quotes (`token[1:-1]`) without unescaping `\\`, `\"`, `\n`, causing `ConstantExpr.to_python()` to double-escape `"line1\nline2"` into `"line1\\nline2"` and `"say \"hi\""` into `"say \\\"hi\\\""`. Also removed the unsafe `ConstantExpr.to_python()` shortcut for strings starting and ending with `"`.
   - **Fix**: Added character-by-character `unescape_mlog_string()` used consistently in `parse_operand_to_expr()`, `semantic_argument_to_expr()`, and `_extract_print_template()`.
4. **MLOG color literals outside `control color` (`semantics.py`, `structured_ir.py`, `dataflow.py`)**
   - **Defect**: `%ff0000` in `set x %ff0000` caused `SyntaxError`, while `draw col %ff0000 ...` and `setmarker color 0 %ff0000 ...` turned `%ff0000` into a Python string `"%ff0000"` instead of the packed color numeric constant.
   - **Fix**: Emitted `raw(...)` for `is_mlog_color_literal()` tokens across `format_semantic_argument()`, `format_operand()`, and `semantic_argument_to_expr()`.
5. **Python keyword destinations & hyphenated MLOG variable names (`structured_ir.py`, `dataflow.py`, `expression.py`, `semantics.py`)**
   - **Defect**: `select`, `uradar`, `packcolor`, `radar`, `spawn`, `bullet`, `message`, and `cutscene` missed `is_python_keyword(dest)` checks; `semantic_argument_to_expr()` returned bare `VariableExpr("is")` for keywords; `AssignNode.to_python()` and `read`/`sensor`/`getlink`/`lookup` destination formatting did not escape embedded quotes; and valid hyphenated MLOG identifiers (e.g., `my-var`) rendered bare (`my - var` subtraction) or as quoted strings (`"my-var"`).
   - **Fix**: Added `is_python_keyword` guards to all destination formatters, wrapped keyword/non-identifier operand tokens via `raw(...)`, recorded non-identifier variable definitions in `collect_program_defined_variables()`, and used `quote_string_literal(dest)` for non-identifier/keyword destinations.
6. **Float `emod` constant folding divergence (`dataflow.py`)**
   - **Defect**: `fold_constants()` folded float `%` using Python `%` unconditionally, turning `op emod x 1e-17 1.0` into `1e-17` while Mindustry `v160.7` (`((a % b) + b) % b`) evaluates `0.0` (per ADR-001).
   - **Fix**: Restricted float `%` folding in `fold_constants()` to cases matching `math.fmod(math.fmod(f1, f2) + f2, f2)` with identical sign bit.

### 3.2 Control Flow, `UnstructuredNode` Fallbacks & Functions (`structurer.py`, `function_analyzer.py`)

7. **Loop with header exit AND conditional back-edge latch (`structurer.py`)**
   - **Defect**: When `has_exit_jump` was True and the loop latch at `max_body_address` was a conditional jump (`jump header cond ...`), `CFGStructurer` excluded the latch instruction from `body_stop` and skipped emitting `if not (latch_cond): break`, silently turning a bounded loop into an over-iterating loop (e.g., `i == 10.0` instead of `3.0`).
   - **Fix**: Emitted `if not (latch_cond): break` for conditional back-edge latches even when `has_exit_jump` is True, and propagated `needs_latch_exit_check=True` to `_build_loop_latch_plan`.
8. **Conditional jump to `stop_address + 1` outside enclosing `else` (`structurer.py`)**
   - **Defect**: Line 1426 accepted `jump_target <= stop_address + 1` even when `is_enclosing_else` was `False`, dropping forward conditional jumps that skipped instruction `stop_address` (`after = 20.0` executed instead of remaining `null`).
   - **Fix**: Entered the deferred-else `IfNode` branch strictly when `is_enclosing_else` is `True`; otherwise fell back to `UnstructuredNode` to preserve the jump.
9. **Multi-exit loops (`for ... else` with `break`) and address-shift corruption of `UnstructuredNode` raw jumps (`structurer.py`)**
   - **Defect**: Multi-exit loops (such as `for ... else` where `break` jumps past `else` to `T > max_body_address + 1`) and any structured loop/transform (`while True: ... if cond: break`, header-temp-inlined `while`, etc.) preceding or enclosing an `UnstructuredNode` with raw `jump(addr, ...)` shifted instruction addresses on recompilation, corrupting raw jump targets (including `mlog_multilevel` from `test_milestone_f_decompiler.py`, which previously entered an infinite loop `RUN_OK:100` on JVM instead of halting at `RUN_OK:26`).
   - **Fix**: Extended Pattern A's gap-exit check to detect internal loop exits skipping past `max_body_address + 1` (excluding outer-loop targets in `loop_stack`), and added `_has_unsafe_address_shift()` in `CFGStructurer.structure()` to fall back the region cleanly to `UnstructuredNode` (preserving inner fallback reasons) whenever address-shifting constructs threaten raw numeric jump targets.
10. **Convention 3 (`proc_*`) misrecovering `stop`/`end` as returning procedures (`function_analyzer.py`)**
    - **Defect**: Convention 3 treated blocks ending with `stop` or `end` as `def proc_N(): ... return`, causing callers (`jump N always 0 0`) to return and execute unreachable instructions after the jump instead of halting.
    - **Fix**: Removed Convention 3 so terminal `stop`/`end` jump patterns are structured or preserved by `CFGStructurer`.
11. **Dropped preamble gaps and shifted `UnstructuredNode` jump targets across function boundaries (`function_analyzer.py`)**
    - **Defect**: When `FunctionAnalyzer` started global structuring at `global_start_addr`, instructions in `[1, global_start_addr)` outside `fn_ranges` were omitted from both generated Python and `SourceMap` (`missing_addresses`), breaking jumps targeting them; additionally, global `UnstructuredNode` raw jumps after `FunctionDef`s had shifted addresses.
    - **Fix**: Added checks for uncovered `[1, global_start_addr)` gaps, global `UnstructuredNode` jumps, and shifted multi-function `UnstructuredNode` jumps, falling back cleanly to `CFGStructurer(self.cfg).structure(recover_expressions=True)`.

---

## 4. Semantic Guarantees & Preserved Fallbacks

- **Executable Parity on Mindustry `v160.7`**: All supported structured constructs (nested `while`/`for`, `break`/`continue`, `if`/`elif`/`else`, short-circuit `and`/`or`/`not`, expressions, functions, memory `cell1`/`bank1`, registers `@counter`/`@unit`/`@time`, `print`/`format`/`printflush`, `content_aware` imports) preserve observable variables, memory slots, text buffer, flushed messages, displays, bound unit, and halted state across `mlog -> decompile -> compile_py`.
- **Zero-Guessing `UnstructuredNode` Fallbacks**: Irreducible CFGs, loop-exit gaps, multi-exit `for ... else` loops, dynamic `@counter` jump tables, cross-scope forward jumps, multi-level outer-loop jumps, and address-sensitive regions remain preserved as `UnstructuredNode` with valid `jump(...)` arguments and complete `SourceMap` coverage.
- **Mirror & API Contracts**: `optimize=False` remains the default; `mlog/decompiler/` and `src/decompiler/` have zero diff; `decompile(...) == decompile_with_source_map(...)[0]` across `content_aware` × `debug` modes.

---

## 5. Remaining Limitations (Documented by Design)

1. **Recursion Rejection (ADR-003)**: `recursive_factorial.mlog` and `recursion.mlog` decompile to valid Python AST with `SourceMap` coverage (`0` missing addresses), and intentionally raise `CompileError` on recompilation because vanilla MLOG has no software call stack.
2. **Non-1:1 Step/Tick Counts on Rotated `while` Loops**: Structured `while` loops that decompile from unrotated assembly recompile into Mindustry's canonical guarded post-test form (Milestone E/P8), executing fewer steps/ticks while preserving all final observable state (`vars`, `memory`, `messages`, `text_buffer`, `halted`).
3. **Unknown Opcodes in `MlogParser`**: `MlogParser.parse()` validates opcodes against `OPCODE_ARG_COUNTS` and rejects unknown opcodes with `MlogParseError`; `instruction_to_python()` provides the safe fallback when constructing `MlogInstruction` IR directly.

---

## 6. Verification Evidence

### 6.1 Added Regression Tests

- [`tests/test_milestone_m_decompiler_fidelity.py`](../../../tests/test_milestone_m_decompiler_fidelity.py): 11 pure-Python tests covering expression precedence, chained comparisons, string escapes, MLOG color literals, keyword/hyphenated identifiers, float `emod` folding, header-exit+conditional-latch loops, `stop_address + 1` guards, `for ... else` multi-exit loops, terminal `stop` preservation, preamble-gap preservation, and all 32 corpus files across `content_aware={False, True}` × `debug={False, True}` + `SourceMap` JSON round-trip.
- [`tests/test_milestone_m_jvm.py`](../../../tests/test_milestone_m_jvm.py): 4 Mindustry `v160.7` JVM differential test methods covering all new regression cases and full differential parity across all 30 non-recursive corpus files under both `content_aware=False` and `content_aware=True` (60 corpus JVM round-trips + edge-case JVM round-trips).
- [`run_tests.py`](../../../run_tests.py): Registered `test_milestone_m_jvm` in `JVM_TEST_MODULES`.

### 6.2 Corpus Coverage (32 `.mlog` files)

- **Decompilation & Syntax (`ast.parse`)**: `32 / 32` across `content_aware={False, True}` × `debug={False, True}` (`128 / 128` combinations).
- **`SourceMap` Coverage (`include_coarse=True`)**: `32 / 32` (`0` missing addresses in all 32 files).
- **Recompilation (`compile_py(..., allow_functions=True, optimize=False, validate=True)`)**: `30 / 30` non-recursive files pass; `2 / 2` recursive corpus files (`recursive_factorial.mlog`, `recursion.mlog`) raise documented `CompileError`.
- **JVM Differential Equivalence (`v160.7`)**: `30 / 30` non-recursive corpus files match on observable variables, memory, text buffer, flushed messages, displays, bound unit, and halted state (`content_aware=False` and `content_aware=True`); `9` files intentionally preserve `UnstructuredNode` fallbacks with byte-for-byte parity.

### 6.3 Test Suite Results

- `diff -rq -x '__pycache__' mlog/decompiler src/decompiler` -> **Pass** (`0` diffs)
- `python3 -m unittest tests/test_milestone_m_decompiler_fidelity.py tests/test_milestone_m_jvm.py tests/test_agent_memory.py -v` -> **21 / 21 Pass** (`29.01s`)
- `python3 run_tests.py --fast` -> **1419 / 1419 Pass** (`0` skipped, `0` failures, `0` errors, `144.83s`)
- `python3 run_tests.py --jvm` -> **709 / 709 Pass** (`0` skipped, `0` failures, `0` errors, `431.14s`)
- `python3 run_tests.py --all` -> **2128 / 2128 Pass** (`0` skipped, `0` failures, `0` errors, `685.10s`)
