# Milestone F1 — Safe Nested `continue` Reconstruction & Return-Expression Simplification

- **Date**: 2026-12-21
- **Baseline**: `main` (`d3111f1` Milestone C + preserved uncommitted Milestone D & E working-tree changes)
- **Target Engine**: Mindustry v8 (`v160.7`, commit `17012d61d`, `archash=7445105cd2`)
- **Modules Modified**:
  - `mlog/decompiler/structurer.py` / `src/decompiler/structurer.py` (synchronized byte-for-byte)
  - `mlog/decompiler/function_analyzer.py` / `src/decompiler/function_analyzer.py` (synchronized byte-for-byte)
- **Test Suites Added**:
  - `tests/test_milestone_f_decompiler.py` (11 unit tests)
  - `tests/test_milestone_f_jvm.py` (4 Mindustry `v160.7` JVM differential test methods, registered in `run_tests.py`)

---

## 1. Reproduced Limitations & Root Causes (F1.1 & F1.3)

### 1.1 Nested `continue` inside Range-Lowered Loops
`Compiler.compile_for()` lowers `for i in range(start, stop, step)` via `_compile_loop()` into either:
- **Pure post-test loop** (when static bounds guarantee $\ge 1$ iteration):
  ```mlog
  body:
    ...
  latch_epilogue:
    op add i i step
    jump body <cond> i stop
  ```
- **Guarded rotated post-test loop** (when entry is not statically guaranteed non-empty):
  ```mlog
    jump exit !<cond> i stop
  body:
    ...
  latch_epilogue:
    op add i i step
    jump body <cond> i stop
  exit:
  ```

In both layouts, `continue` compiles to `jump latch_epilogue always 0 0` — targeting the `op add i i step` instruction immediately preceding the back-edge jump `L`.

Previously:
1. `Pattern A0` (`_rotated_continue_target`) only recorded `L` (`latch_instr.address`), not `latch_epilogue` (`op add i i step`), and `Pattern A` (used for unguarded post-test `for i in range(n)` with static bounds) did not record any latch continuation target at all.
2. When `continue` appeared inside a nested `if` branch (or followed statements inside an `if`, or appeared in `if/else` / alongside `break`), `CFGStructurer._structure_range()` fell back to `UnstructuredNode`:
   `# [UNSTRUCTURED REGION]: Unstructured unconditional jump to address <latch_epilogue>`.
3. Additionally, when a nested `if cond: continue` appeared after another statement inside an outer `if` (e.g. `if i > 0: s += 1; if i == 2: continue; s += i`), `Pattern C` (`has_else`) mistook the inner `jump <latch_epilogue> always` for a skip-else jump of `if i > 0:`, turning `s += i` into a false `else:` branch and emitting an ADR-004 deferred-else `UnstructuredNode` on the inner conditional.

### 1.2 `__retval_<fn> = expr; return` Representation
Since Milestone A, `Compiler.compile_return()` passes `target_dest=f"__retval_{fn_name}"` directly to `compile_expr()`, producing instructions such as `op add __retval_f a b`, `read __retval_f cell1 0`, or `select ...` immediately before `set @counter __ret_f`. Because `Pattern A1` in `CFGStructurer` only absorbed preceding `set __retval_fn ...` instructions before `DataflowTransformer` ran, and `FunctionAnalyzer._analyze_candidate_parameters_and_returns()` only checked `pi.opcode == "set"` when detecting `cand.retval_var`, functions returned as:
```python
def add2(a, b):
    __retval_add2 = a + b
    return
```
And direct user-function tail calls (`return f(x)`) emitted `CallNode(target="__retval_g")` followed by `ReturnNode(value=None)`:
```python
def g(x):
    __retval_g = f(x)
    return
```

---

## 2. Architecture Decision: `ForNode` vs Safe `WhileNode` Epilogue Emission (F1.2)

We evaluated three candidate representations:

1. **Dedicated `ForNode` (`for i in range(...)`)**: Rejected.
   - MLOG `compile_for` does **not** match Python `for i in range(...)` semantics when:
     - the loop variable `i` is reassigned inside the loop body (in MLOG `i = 4; continue` increments `4 + step`, whereas Python `range()` overwrites `i` with the next iterator element);
     - `stop` is a mutable variable modified in the body (in MLOG `jump ... i n` re-reads `n`; Python `range(n)` freezes `n` on entry);
     - `i` is read after the loop terminates (`0` on empty loop, `stop` on normal exhaustion vs `stop - step` or unbound in Python);
     - hand-written MLOG loops use an increment epilogue without coming from Python `range()`.
   - Adding `ForNode` would also touch `structured_ir.py`, `dataflow.py`, `sourcemap.py`, `dsl_symbols.py`, `naming.py`, and existing test assertions while violating the rule against assuming loop-variable immutability.

2. **Safe `WhileNode` + Verified Latch-Epilogue Pre-Continue Emission (Chosen)**:
   - Keeps `WhileNode` as the canonical structured loop IR.
   - For single-latch loops (`len(loop.latches) == 1`, `loop.exit_address <= loop.max_body_address + 1`, `latch_instr.address == loop.max_body_address`), `CFGStructurer._build_loop_latch_plan()` checks whether `latch_block.start_address > loop.header_address` and all instructions in `epilogue = latch_block.instructions[:-1]` (`[U, L)`) are straight-line, non-jump, non-terminal, non-call, non-return instructions.
   - When an unconditional or conditional jump targets `U = latch_block.start_address`:
     - If `target == stop_address and curr_addr == stop_address - 1`, it naturally falls through to `U` with zero duplication.
     - Otherwise, `_emit_continue_with_plan()` emits the epilogue instructions `[U, L)`, followed by the loop exit check `if not C: break` **when and only when** the loop is a bottom-tested `while True:` (`needs_latch_exit_check=True`, preventing an extra iteration past `stop` on `continue`), followed by `ContinueNode`.
   - In `Pattern C` (`has_else`), if `deferred_else_target` fails to flatten on a `then` body whose `last_then_instr` targets a proven loop `continue`/`break` address, `CFGStructurer` falls back cleanly to the single-branch `if` form (`has_else = False`) instead of creating a false `else` and emitting an `UnstructuredNode`.
   - Multi-level jumps from an inner loop to an outer loop's `latch_address` or `epilogue_start` continue to emit `UnstructuredNode` (`Multi-level jump to outer loop`).

3. **Unstructured Fallback for Unproven Loops & Address-Preservation Guard**: Retained.
   - Multi-latch loops (e.g. dynamic-step `for i in range(a, b, step)`), irreducible CFGs, exit-gap loops (`exit_address > max_body_address + 1`), and multi-level outer-loop jumps remain `UnstructuredNode` with preserved raw instructions.
   - **Address-Preservation Guard**: When a region contains any `UnstructuredNode` (raw numeric `jump(addr, ...)`), expanding a 1-slot jump into multiple pre-continue epilogue/exit-check instructions would shift downstream instruction addresses on recompilation. Therefore, if `_has_unstructured_nodes(body)` is True and epilogue/exit-check duplication occurred, `CFGStructurer.structure()` re-structures the region with `_allow_epilogue_continue = False` so raw jump addresses stay exact.

---

## 3. Return-Expression Simplification (F1.3)

1. In `FunctionAnalyzer._analyze_candidate_parameters_and_returns()`, return-register detection now checks `get_instruction_dest_var(pi)` rather than `pi.opcode == "set"`, so functions whose callers ignore the return value (and whose body uses `op`/`read`/`sensor`/`select` into `__retval_<fn>`) still identify `cand.retval_var`.
2. In `FunctionAnalyzer._reconstruct_function()`, after `DataflowTransformer().transform_scope()` completes on a fully structured body, `_fold_retval_returns(nodes, cand.retval_var)` recursively walks `nodes` (and nested `IfNode`/`WhileNode` bodies) and folds **only strictly adjacent** pairs:
   - `AssignNode(target=retval_var, value=expr)` + `ReturnNode(value=None)` $\to$ `ReturnNode(value=expr, source_addresses=merged)` (when `expr` is a valid returnable expression: `ConstantExpr`, `VariableExpr`, `UnaryExpr`, `BinaryExpr`, `CallExpr`, or `IfExpExpr`, never `FormattedStringExpr` or `UnknownExpr`).
   - `CallNode(func_name=g, args=args, target=retval_var)` + `ReturnNode(value=None)` $\to$ `ReturnNode(value=CallExpr(g, args), source_addresses=merged)`.
3. Non-adjacent assignments to `__retval_<fn>` (e.g. default values before conditional branches) and assignments targeting a different function's `__retval_*` are never removed or folded.

---

## 4. Before / After Decompiler Examples

### Example 1: Nested `continue` inside `for i in range(6)` (Top-Level & Function)
```python
# Before F1
from mlog import jump, op

s = 0
i = 0
while True:
    if i > 0:
        s = op("add", s, 1)
        if i == 2:
            # [UNSTRUCTURED REGION]: Unstructured unconditional jump to address 8
            jump(8, "always", 0, 0)  # addr 5
        s = op("add", s, 10)
    s = op("add", s, i)
    i = op("add", i, 1)
    if i >= 6:
        break
```

```python
# After F1 (100% structured, recompilable, JVM-identical)
s = 0
i = 0
while True:
    if i > 0:
        s = s + 1
        if i == 2:
            i = i + 1
            if i >= 6:
                break
            continue
        s = s + 10
    s = s + i
    i = i + 1
    if i >= 6:
        break
```

### Example 2: `for i in range(n)` inside Function + Return Folding
```python
# Before F1
from mlog import jump, op

def fn(n):
    s = 0
    i = 0
    while i < n:
        if i > 1:
            s = op("add", s, 1)
            if i == 3:
                # [UNSTRUCTURED REGION]: Unstructured unconditional jump to address 10
                jump(10, "always", 0, 0)  # addr 7
            s = op("add", s, 10)
        s = op("add", s, i)
        i = op("add", i, 1)
    return s
```

```python
# After F1 (no exit-check needed in guarded `while i < n:`)
def fn(n):
    s = 0
    i = 0
    while i < n:
        if i > 1:
            s = s + 1
            if i == 3:
                i = i + 1
                continue
            s = s + 10
        s = s + i
        i = i + 1
    return s
```

### Example 3: Return-Expression Folding
```python
# Before F1
def add2(a, b):
    __retval_add2 = a + b
    return

def direct_call(x):
    __retval_direct_call = add2(x, 5)
    return

# After F1
def add2(a, b):
    return a + b

def direct_call(x):
    return add2(x, 5)
```

---

## 5. Structured Coverage & Verification Summary

- **Structured vs Fallback Cases**:
  - **Structured (`is_fully_structured=True`)**: nested `continue` at 2–3+ levels, trailing nested `continue`, short-circuit `and` nested `continue`, positive & negative `range(a, b, step)` with static step, `if/else` multi-branch `continue`, `continue` + `break` combinations, nested loops with independent `continue` targets, loop-variable reassignment (`i = 4; continue`), function calls in loop conditions & bodies, and direct/compound/side-effecting return expressions.
  - **Intentional Fallback (`is_fully_structured=False`)**: dynamic-step `for i in range(a, b, step)` with nested `continue` (multi-latch loop) and multi-level jumps from inner loops to outer-loop epilogues; both retain valid `UnstructuredNode` fallbacks with 100% `SourceMap` address coverage and clean recompilation.
- **32-File Hardening Corpus**: `32/32` decompile cleanly; `30/32` recompile (`2` intentional ADR-003 recursion rejections); `23/32` fully structured.
- **Regression & JVM Tests**:
  - `tests/test_milestone_f_decompiler.py`: `11/11` passed (`optimize=False` and `optimize=True`).
  - `tests/test_milestone_f_jvm.py`: `4/4` Mindustry `v160.7` JVM differential tests passed (`vars`, `memory`, `text_buffer`, `halted` parity).
  - Full JVM tier (`python3 run_tests.py --jvm`): `689/689` passed (`0` skipped, `0` failures, `0` errors).
  - Full suite (`python3 run_tests.py --all`): `2030/2030` passed (`0` skipped, `0` failures, `0` errors).

---

## 6. Remaining Limitations & Recommendation for Milestone G

- **Dynamic-step `for i in range(a, b, step)`**: Because `compile_for()` emits a 2-branch entry guard and 2-branch latch (`step <= 0` vs `step > 0`), nested `continue` inside dynamic-step loops remains `UnstructuredNode` unless multi-latch epilogue fusion is added later.
- **Recommended Milestone G**:
  - Unify multi-latch dynamic-step `range` loop recovery (if real-world scripts need it), clean up `main` user-function name collision in `dsl_symbols.py` (`MLOG_EXPORTS` check), and evaluate `ASTValidator` / `Compiler` micro-optimizations only where profiling shows measurable impact.
