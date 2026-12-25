# Milestone K1 & K2 — Intrinsic Dispatch Correctness & User-Function Resolution

- **Date**: 2026-12-22
- **Repository / Branch**: `mlog-py` / `main` (building on preserved uncommitted Milestones G, H, I, and J)
- **Target Engine**: Mindustry v8 (`v160.7`)
- **Modules Modified**:
  - `mlog/parser.py` / `src/parser.py` (synchronized byte-for-byte)
  - `mlog/compiler.py` / `src/compiler.py` (synchronized byte-for-byte)
- **Test Suites Added**:
  - `tests/test_milestone_k_intrinsics.py` (9 pure-Python regression tests)
  - `tests/test_milestone_k_jvm.py` (Mindustry `v160.7` JVM execution & round-trip tests)

---

## 1. Root Cause Audit (K1)

While `Compiler.compile_call()` checked `if self.allow_functions and func_name in self.functions:` before intrinsic dispatch (allowing `def sensor(x):`, `def min(x):`, `def print(x):`, etc.), five earlier call-routing paths intercepted `raw(...)` and `len(...)` unconditionally before user-function resolution:

1. `Compiler.compile_expr()` (`ast.Call`): checked `fn_id == "raw"` (`compile_raw_value()`) and `fn_id == "len"` before `self.compile_call()`.
2. `Compiler.compile_assignment()`: checked `fn_id == "raw"` (`compile_raw_value()`) and skipped `compile_call()` when `fn_id == "len"`.
3. `Compiler.compile_stmt()` (`ast.Expr` of `ast.Call`): checked `fn_id == "raw"` (`compile_raw_value()`) and skipped `compile_call()` when `fn_id == "len"`.
4. `Compiler.format_intrinsic_arg()`: intercepted `raw(...)` as `RawValue(...)` even when `"raw" in self.functions`, silently miscompiling e.g. `print(raw(5))` into `print 5` instead of invoking user function `raw(5)`.
5. `Compiler._pure_expr_cost()`: treated `raw("<str>")` as zero-cost pure register access even when `"raw" in self.functions`, allowing `while raw("x") > 0:` loop rotation to duplicate a user-function call.

Additional dispatch gaps identified in the audit:
- `ASTValidator.visit_Call()` intercepted `len(...)` before checking `self.allow_functions and func_name in self.defined_functions`, and allowed keyword arguments on user functions whose names collided with `_INTRINSICS_WITH_KEYWORDS` (`read`, `sensor`, `uradar`).
- `ASTValidator.visit_FunctionDef()` accepted nested or conditional `def` statements even though `Compiler.compile()` only registers module top-level functions in `self.functions` and `compile_function_def()` resets `self._current_function = None` on exit (causing `'return' outside of function` or silent inline emission).
- Calling a function parameter sharing a callable name (`def f(raw): return raw("@time")`, `def f(sensor): return sensor(...)`, `def f(op): return op.add(...)`) silently bypassed the scalar parameter and dispatched to the outer intrinsic/namespace.
- Tuple unpacking (`a, b, c, d = unpackcolor(...)` / `ulocate(...)`) and namespace calls (`draw.clear(...)`) were not guarded when shadowed by a module-level user function (`def unpackcolor`, `def draw`).

---

## 2. Explicit Deterministic Resolution Rules (K2)

Python variable scoping and MLOG DSL intrinsic dispatch are **not** interchangeable: MLOG variables live in flat hardware registers (`raw = raw("@time")` and `def f(raw): return raw + 1` followed by `t = raw("@time")` remain valid DSL programs). Resolution therefore distinguishes **callable definitions** (`def name(...)`) from **value registers** (`name = ...`) using four explicit rules:

1. **Module-Level Function Definitions Only**:
   - Nested or conditional `def` statements are rejected explicitly in both `ASTValidator.visit_FunctionDef()` and `Compiler.compile_stmt()` (`"nested or conditional function definitions are not supported; define functions at module level"`).
2. **Parameter Shadowing Guard on Calls**:
   - Inside `def f(p1, ...):`, reading/writing `p1` as a value (`p1 + 1`) remains valid.
   - Calling `p1(...)` or accessing a callable namespace method `p1.method(...)` inside `f` is rejected with a `CompileError` (`"cannot call parameter '...' as a function inside '...'"`), preventing silent bypass of a scalar parameter.
   - Calls outside `f` (at module level or inside other functions without parameter `p1`) remain unaffected.
3. **User-Defined Function Precedence over Intrinsics & Special Forms**:
   - When `allow_functions=True` and `fn_id in self.functions` (or `self.defined_functions` in `ASTValidator`):
     - `fn_id(...)` dispatches to the user-defined function across **all** positions: expressions (`compile_expr`), assignment RHS (`compile_assignment`), statements (`compile_stmt`), intrinsic arguments (`format_intrinsic_arg` falls through to `compile_expr`), and `_pure_expr_cost` (returns `None`).
     - Keyword arguments on user-function calls are rejected (`"keyword arguments are not supported in call to function '...'"`).
     - Tuple unpacking (`unpackcolor`/`ulocate`) and namespace attribute calls (`ns.method()`) on a shadowed function name are rejected with explicit `CompileError` diagnostics.
     - Direct/indirect recursion (`def raw(x): return raw(x - 1)`) continues to be caught by `_collect_function_call_sites()` / `_reject_recursive_functions()`.
4. **Built-in DSL `raw(...)` & `len(...)` Fallback**:
   - When `allow_functions=False` or `fn_id not in self.functions`, `raw(...)` and `len(...)` retain 100% of their existing DSL intrinsic and raw-token behavior (with or without explicit `from mlog import raw`).

### Compatibility Trade-off & Documented Ambiguity

Because `mlog-py` uses a single flat module callable namespace without `mlog.raw(...)` qualified calls or `from mlog import raw as r` aliasing, **a module-level `def raw(...):` shadows the built-in `raw(...)` escape hatch across that module**. Simultaneous use of both a user-defined `def raw(...)` and the unqualified `raw("@token")` escape hatch in the same module is therefore not possible without changing the import/namespace syntax; the smallest deterministic rule is consistent module-level shadowing matching `def sensor(...)`, `def print(...)`, and `def min(...)`.

---

## 3. Semantic & Regression Verification (K5)

- **Pure-Python Regression (`tests/test_milestone_k_intrinsics.py`)**: 9 tests covering `def raw(...)` in assignments, expressions, statements, helper functions, intrinsic args (`print(raw(6))`, `op('add', raw(3), 1)`), `while` condition rotation safety, `raw -> raw` recursion rejection, module shadowing vs `from mlog import raw`, preserved `raw(...)` escape hatch when unshadowed, `def len` / `def sensor` / `def min` / `def read` / `def unpackcolor` / `def draw`, nested/conditional `def` rejection, parameter shadowing diagnostics, and `Compiler` instance reuse.
- **Mindustry `v160.7` JVM Execution (`tests/test_milestone_k_jvm.py`)**:
  - Executed `def raw(x): return x * 2 + 1` across direct calls, nested helper calls, `op('add', raw(2), 10)`, `while raw(i) < 7:`, and `print(raw(6))` on real `LExecutor`, verifying exact runtime `vars` (`v1=11.0`, `v2=12.0`, `v3=15.0`, `acc=9.0`), `text_buffer="13:9"`, and `halted=True`.
  - Executed `def len(a, b)`, `def min(x)`, `def sensor(x)`, and `def bump(raw)` alongside `raw("@copper")` and `raw = raw("@time")` on JVM (`out=150.0`, `a=15.0`, `tok="copper"`, `text_buffer="15copper"`).
  - Verified full `compile_py` -> `decompile` -> `compile_py` -> JVM execution round-trip for a program defining `def raw(x):`.
