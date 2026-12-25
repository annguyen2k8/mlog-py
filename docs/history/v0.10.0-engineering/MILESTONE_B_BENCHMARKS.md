# Milestone B — Constant Folding & Dead Jump Elimination Benchmarks

- **Date**: 2026-12-20
- **Baseline Commit**: `3fa950c` (`main`, Milestone A)
- **Target Engine**: Mindustry v8 (`v160.7`, commit `17012d61d`, `archash=7445105cd2`)
- **Environment**: Linux `aarch64` (Termux), `Python 3.14.10`, `OpenJDK 21.0.13.1`

---

## 1. Implementation Details

Milestone B implements three compiler optimizations from [`docs/COMPILER_PERFORMANCE_AUDIT.md`](COMPILER_PERFORMANCE_AUDIT.md) in `mlog/compiler.py` (synchronized byte-for-byte with `src/compiler.py`):

### B1 — Negative Numeric Literal Folding
- **`ConstantFolder.visit_UnaryOp` (`ast.USub`)**: Folds `ast.UnaryOp(ast.USub, ast.Constant(v))` for finite numeric `int`/`float` literals (excluding `bool`), preserving nested unary expressions (`-(-5) -> 5`, `-(2 + 3) -> -5`) and negative `range()` steps (`range(50, 0, -1)` -> `op add i i -1`).
- **`Compiler.compile_expr` (`ast.UnaryOp` / `ast.USub`)**: Directly emits negative numeric literal tokens (`-1`, `-5`, `-3.14`, `-0.0`) via `IRSet` or inline operand strings even when `fold_constants=False`, while keeping dynamic unary minus (`-x`, `-(x + 1)`) as `op sub dest 0 val` and `-True` as `op sub dest 0 true`.

### B2 — Constant Branch Folding (`if` / `while`)
- **`_constant_truthiness(node)`**: Evaluates pure compile-time truthiness in Mindustry Logic for `if` and `while` conditions when `self.fold_constants` is enabled, including `ast.Constant` (finite `int`, finite `float`, `bool`, `None`), `ast.Not`, and short-circuiting `ast.BoolOp` (`and` / `or`, folding `0 and f()` / `1 or f()` while refusing to fold `f() and 0`).
- **`Compiler.compile_if()`**: When `_constant_truthiness(node.test)` is `True` or `False`, compiles only the reachable branch (`node.body` or `node.orelse`) with zero branch jumps.
- **`Compiler.compile_while()`**: When `_constant_truthiness(node.test)` is `True`, emits the guard-free loop (`rotate=False`); when `False`, skips the loop body and compiles only `node.orelse` (if present) in the enclosing scope.
- **`ConstantFolder` finite-float hardening**: Guarded `ast.Not`, `ast.BoolOp`, and `ast.IfExp` against non-finite floats (`NaN` / `Inf`) so Mindustry runtime behavior is never altered.

### B3 — CFG-Based Dead Jump Elimination
- **`Compiler._ir_range_always_terminates(start_idx, end_idx)`**: Performs control-flow reachability analysis over `self.instructions[start_idx:end_idx]` tracking local `IRLabel` targets, conditional and unconditional `IRJump` edges, `IRRaw` terminators (`stop`, `end`), `IRSet(to="@counter")` returns, and user function call return-site labels (`IRSet(from_=ret_site_lbl)` before `jump __fn_*`).
- **`Compiler.compile_if()`**: Omits the trailing `IRJump(target=end_label, cond="always")` before `else_label` whenever `_ir_range_always_terminates` proves the `if`/`elif` body cannot fall through.
- **`Compiler._compile_loop(rotate=False)`**: Omits the trailing unconditional back-jump `IRJump(target=start_label, cond="always")` when `emit_latch_update is None` and the loop body always terminates (`break`, `return`, `stop()`, `end()`), while preserving `continue` targets (`start_label`) and loop boundaries.

---

## 2. Target Semantic Rules

### Negative Integer Boundary Behavior (Mindustry v160.7)
Direct probing against Mindustry `v160.7` `LParser` / `LAssembler` / `LExecutor` established:

| Input Literal / Expression | Emitted MLOG | Mindustry v160.7 Runtime Value | Reason |
| :--- | :--- | :--- | :--- |
| `-0` | `set x 0` | `0.0` | Integer `-0 == 0` |
| `-0.0` | `set x -0.0` | `-0.0` | Exact IEEE-754 negative zero preserved |
| `-9007199254740991` (`-(2^53 - 1)`) | `set x -9007199254740991` | `-9007199254740991.0` | Exact IEEE-754 double integer |
| `-9223372036854775807` (`-(2^63 - 1)`) | `set x -9223372036854775807` | `-9.223372036854776e+18` | Valid literal token in Mindustry v160.7 |
| `-9223372036854775808` (`-2**63` literal) | `op shl x 1 63` | `-9.223372036854776e+18` (`Long.MIN_VALUE`) | **Critical exception**: raw `-9223372036854775808` parses to `'null'` in Mindustry v160.7 |
| `-2**63` (power expr) | `op pow __tmp0 2 63` / `op sub x 0 __tmp0` | `-9.223372036854776e+18` | `2**63` exceeds `MAX_SAFE_INT` (`2^53 - 1`) |
| `-(-9223372036854775808)` | `op shl __tmp0 1 63` / `op sub x 0 __tmp0` | `+9.223372036854776e+18` | Inner `-2**63` kept unfolded |
| `-9223372036854775809` (`-(2^63 + 1)`) | `CompileError` | Rejected | Exceeds signed 64-bit integer range |
| `-1e309` (`-inf`) | `op sub x 0 inf` | `0.0` (uninit var) | Non-finite floats not folded |

### Mindustry String & `None` Truthiness
Mindustry `LExecutor` evaluates truthiness via `equal <val> 0` / `notEqual <val> 0`:
- **Strings (`""`, `"hi"`, `"0"`)**: In Mindustry `v160.7`, `"" == 0` is `false` (`"" != 0` is `true`). **All strings, including `""`, are truthy in Mindustry.**
- `_constant_truthiness` returns `None` for all `str` values, so `if ""`, `if not ""`, `while ""`, and `while not ""` are **never** folded using Python's string truthiness rules (`bool("") == False`) and always defer to runtime evaluation.
- **`None` (`null`)**: In Mindustry `v160.7`, `null == 0` is `true` (`null` is falsy), verified on JVM for `if None:`, `if not None:`, `while None:`, and `while not None:`.

### Control-Flow Safety
- `_ir_range_always_terminates` performs CFG reachability rather than adjacent-instruction pattern matching:
  - Nested `if/else` where **both** branches terminate omits the outer `jump if_end always 0 0`; if **either** branch can fall through, the outer jump is preserved.
  - User function calls (`IRSet(to="__ret_<fn>", from_=ret_site_lbl)` + `IRJump(target="__fn_<fn>", cond="always")`) keep `ret_site_lbl` reachable in the CFG so jumps after calls are never falsely pruned.
  - Explicit numeric `jump(addr, "always", 0, 0)` calls conservatively return `False` so raw/unstructured address layouts are never shifted.
  - `_compile_loop(rotate=False)` only prunes the trailing `jump start_label always 0 0` when `emit_latch_update is None` and the loop body always terminates (`continue` still targets `start_label`).

---

## 3. Before / After Benchmark Comparisons (Mindustry v160.7 JVM)

All workloads were compiled against baseline `3fa950c` and Milestone B under identical settings (`allow_functions=True`, `ipt = 8` instructions/tick, `max_steps = 10000`) and executed on the same Mindustry `v160.7` `LExecutor` JVM harness. Compile time is the median of 15 runs (`time.perf_counter()`).

| Stage | Workload | Compile (ms) Base -> Opt | Instrs Base -> Opt | Jumps Base -> Opt | Temps Base -> Opt | JVM Steps Base -> Opt | JVM Ticks Base -> Opt | Output Equiv |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **B1** | `b1_small_arith` | 0.940 -> 0.925 | 9 -> 6 (**-33.3%**) | 0 -> 0 | 4 -> 1 (**-75.0%**) | 9 -> 6 (**-33.3%**) | 2 -> 1 (**-50.0%**) | `True` |
| **B1** | `b1_range_neg_step` | 0.837 -> 0.762 | 9 -> 7 (**-22.2%**) | 1 -> 1 | 3 -> 1 (**-66.7%**) | 254 -> 203 (**-20.1%**) | 32 -> 26 (**-18.8%**) | `True` |
| **B1** | `b1_float_array_neg` | 1.256 -> 1.286 | 12 -> 9 (**-25.0%**) | 0 -> 0 | 7 -> 4 (**-42.9%**) | 12 -> 9 (**-25.0%**) | 2 -> 2 (0.0%) | `True` |
| **B1** | `b1_large_neg_heavy` | 15.453 -> 15.670 | 162 -> 122 (**-24.7%**) | 0 -> 0 | 80 -> 40 (**-50.0%**) | 162 -> 122 (**-24.7%**) | 21 -> 16 (**-23.8%**) | `True` |
| **B2** | `b2_const_branches` | 1.789 -> 1.332 | 21 -> 7 (**-66.7%**) | 10 -> 1 (**-90.0%**) | 0 -> 0 | 503 -> 203 (**-59.6%**) | 63 -> 26 (**-58.7%**) | `True` |
| **B2** | `b2_if_const_chain` | 1.305 -> 1.007 | 19 -> 7 (**-63.2%**) | 10 -> 2 (**-80.0%**) | 0 -> 0 | 11 -> 6 (**-45.5%**) | 2 -> 1 (**-50.0%**) | `True` |
| **B3** | `b3_if_elif_break_continue` | 1.454 -> 1.457 | 18 -> 15 (**-16.7%**) | 10 -> 7 (**-30.0%**) | 1 -> 1 | 208 -> 208 (0.0%) | 26 -> 26 (0.0%) | `True` |
| **B3** | `b3_functions_return_pos` | 1.754 -> 1.797 | 24 -> 22 (**-8.3%**) | 7 -> 5 (**-28.6%**) | 1 -> 1 | 519 -> 519 (0.0%) | 65 -> 65 (0.0%) | `True` |
| **B3** | `b3_nested_terminators_pos` | 1.880 -> 1.821 | 26 -> 23 (**-11.5%**) | 9 -> 6 (**-33.3%**) | 1 -> 1 | 224 -> 224 (0.0%) | 28 -> 28 (0.0%) | `True` |

*Notes*:
- B1 and B2 reduce both static code size and runtime steps/ticks inside loops and arithmetic-heavy programs.
- B3 reduces static instruction count and jump count (freeing slots under Mindustry's 1,000-instruction / 500-jump limit) without altering dynamic execution paths (`0%` step delta on paths that previously jumped over unreachable jumps).
- Benchmark gains are workload-specific and depend on the prevalence of negative literals, compile-time constant branches, and terminating `if`/`elif`/`while` branches.

---

## 4. Regression Coverage & Verification Results

### New Test Suites Added
- [`tests/test_milestone_b_codegen.py`](../../../tests/test_milestone_b_codegen.py) (19 unit tests):
  - B1: negative ints/floats/`-0`/`-0.0`, arithmetic/precedence, negative `range()` steps, nested unary (`-(-5)`, `-(-(-5))`, `~(-5)`), `-2**63` (`op shl` & `op pow`), `-9223372036854775807`, `-9223372036854775809` rejection, dynamic `-x`, decompiler roundtrip.
  - B2: numeric/bool/`None`/`IntEnum` constant branches, `""` / `not ""` string truthiness preservation in `if` and `while`, `while False`/`0`/`None` with `else`, nested `if/elif` inside loops, short-circuit `0 and f()` vs side-effecting `f() and 0`, non-finite float preservation.
  - B3: dead jump elimination after `return`, `break`, `continue`, `stop()`, `end()`, nested CFG (both branches terminate vs single branch terminates), user-function call return-label preservation, `while True` with `continue` + `break`, decompiler roundtrip.
- [`tests/test_milestone_b_jvm.py`](../../../tests/test_milestone_b_jvm.py) (9 Mindustry `v160.7` JVM differential tests, registered in `run_tests.py`):
  - B1: negative literals & arithmetic parity (`fold_constants=True` vs `False`), negative `range()` steps, signed 64-bit boundary differential tests (`-9223372036854775808`, `-2**63`, `-9223372036854775807`, `-9007199254740991`).
  - B2: Mindustry `""` string truthiness (`if ""`, `if not ""`, `while ""`, `while not ""`), numeric/`bool`/`None`/`IntEnum` branches, side-effecting conditions.
  - B3: nested `if/elif/break/continue` loops + `BlockArray` memory & decompiler roundtrip on JVM, nested `return` + function calls + decompiler roundtrip on JVM, `stop()`/`end()`/`while True` + halt state & decompiler roundtrip on JVM.

### Existing Test Updates (Intentional Codegen Improvements)
- [`tests/test_constant_folding.py`](../../../tests/test_constant_folding.py): updated `test_standalone_unary_minus_and_invert_preserved` (`set x -5`, keeping `-z` dynamic) and `TestConstantBranchFolding` (verified folded when `fold_constants=True` and preserved when `fold_constants=False`).
- [`tests/test_array.py`](../../../tests/test_array.py): updated `test_float_array_declaration` (`write -0.001 cell1 10`).
- [`tests/test_bitwise_support.py`](../../../tests/test_bitwise_support.py): updated `test_negative_numbers` (`op not res -5 0`, keeping `~(-x)` dynamic check).
- [`tests/test_p8_remediation.py`](../../../tests/test_p8_remediation.py): updated `while False` / `while 0` tests (verified folded when `fold_constants=True`, guard preserved when `fold_constants=False`) and `test_nested_while_loops` / `test_while_true_with_else_block` (pruned dead `jump 0 always 0 0` after `break`).
- [`tests/test_decompiler_phase2.py`](../../../tests/test_decompiler_phase2.py): updated `test_multiple_breaks_and_continues_in_elif_chain` to verify structured `if ... continue / break` recovery and byte-identical recompile roundtrip.
- [`tests/test_loop_jvm_differential.py`](../../../tests/test_loop_jvm_differential.py): updated `while_false` subtest to assert `set s 5` with zero jumps.

### Verification Summary
- `diff -q mlog/compiler.py src/compiler.py`: **Pass (`SYNC_OK`)**
- `python3 tools/build_harness.py --test`: **Pass** (`Sanity test passed! Assembled 3 instructions cleanly.`)
- `python3 tests/test_agent_memory.py`: **6 / 6 Pass** (`0.027s`)
- `python3 run_tests.py --jvm`: **669 / 669 Pass** (`0` skipped, `0` failures, `0` errors, `159.62s`)
- `python3 run_tests.py --all`: **1922 / 1922 Pass** (`0` skipped, `0` failures, `0` errors, `322.95s`)

---

## 5. Remaining Limitations & Recommended Next Milestone

- **Remaining Limitations**:
  - Cross-statement / peephole IR optimizations (redundant `set x x`, fallthrough jumps, jump threading across blocks, single-use `__tmp*` copy propagation, and dead-statement pruning inside a basic block after `return`/`break`/`stop`/`end`) are intentionally deferred so AST-lowering remains minimal and ADR-003/ADR-004 raw-gap preservation stays intact.
  - Sequential `if/elif` fallback `set @counter __ret_<fn>` at the end of `compile_function_def` when every branch returns is left in place when `return` is not a top-level statement in `node.body`.
- **Recommended Next Milestone (Milestone C)**:
  - Implement **Proposal 5** from [`docs/COMPILER_PERFORMANCE_AUDIT.md`](COMPILER_PERFORMANCE_AUDIT.md): opt-in/sound IR Peephole & CFG Optimizer in `mlog/optimizer.py` (fallthrough jump elimination, jump threading, self-copy & single-use temp propagation, and liveness-scoped `__tmp*` register recycling).
