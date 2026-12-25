# Milestone L — Decompiler Lexical Scope Correctness & AST Traversal Optimization

- **Date**: 2026-12-22
- **Baseline**: `main` at `beacb58c97506ac2d7508261e9238beef5452010` (`Complete compiler correctness and optimizer milestones G-K`)
- **Modules Modified (`mlog/` ↔ `src/` byte-for-byte synchronized)**:
  - [`mlog/decompiler/content_resolver.py`](../../../mlog/decompiler/content_resolver.py) / [`src/decompiler/content_resolver.py`](../../../src/decompiler/content_resolver.py)
  - [`mlog/decompiler/function_ir.py`](../../../mlog/decompiler/function_ir.py) / [`src/decompiler/function_ir.py`](../../../src/decompiler/function_ir.py)
  - [`mlog/decompiler/sourcemap.py`](../../../mlog/decompiler/sourcemap.py) / [`src/decompiler/sourcemap.py`](../../../src/decompiler/sourcemap.py)
  - [`mlog/decompiler/dsl_symbols.py`](../../../mlog/decompiler/dsl_symbols.py) / [`src/decompiler/dsl_symbols.py`](../../../src/decompiler/dsl_symbols.py)
  - [`run_tests.py`](../../../run_tests.py) (registered `test_milestone_l_jvm` in `JVM_TEST_MODULES`)
- **Tests Added**:
  - [`tests/test_milestone_l_scope.py`](../../../tests/test_milestone_l_scope.py) (14 pure-Python regression tests)
  - [`tests/test_milestone_l_jvm.py`](../../../tests/test_milestone_l_jvm.py) (2 Mindustry `v160.7` JVM differential tests)

---

## 1. L1 — Audit of `is_content_shadowed()` & Current Behavior

### 1.1 Callers Traced
1. [`FunctionProgram.to_python()`](../../../mlog/decompiler/function_ir.py#L110-L122): computes `effective_content_aware = content_aware and not is_content_shadowed(self)` for both `debug=False` and `debug=True`.
2. [`StructuredProgram.to_python()`](../../../mlog/decompiler/structured_ir.py#L794-L806): computes `effective_content_aware = content_aware and not is_content_shadowed(self)`.
3. [`SourceMapEmitter.emit_program()`](../../../mlog/decompiler/sourcemap.py#L499-L513): computes `effective_content_aware = self.content_aware and not is_content_shadowed(program)`.

### 1.2 Baseline Issues Identified
1. **Program-wide shadowing leak in `is_content_shadowed()`**:
   - `_nodes_define_content()` walked `program.body` (which on `FunctionProgram` includes `self.functions` and `self.global_statements`) and every `func` in `program.functions` (`param_names` and `func.body`).
   - Consequently, a parameter `def f(content):` or local assignment `def f(): content = 5` disabled `content_aware` resolution across the **entire** program, suppressing `content.*` in unrelated sibling functions `g()` and module-level `global_statements`.
   - Conversely, disabling `content_aware` per-function inside `f` while preserving `content_aware=True` in unshadowed sibling/module scopes avoids emitting invalid `content.items.*` inside `f` (where `content` is bound locally) while preserving canonical `content.*` everywhere else.
2. **Missing raw instruction destination checks**:
   - `_nodes_define_content()` only inspected `.target == "content"`, missing raw `InstructionNode` / `UnstructuredNode` writes (`set content ...`) when `defined_variables` was unset on `FunctionProgram`.
3. **AST visitor edge cases in `_DSLSymbolASTVisitor`**:
   - **Module-scope `if`/`else` and `try`/`except` branches**: `module_scope.assigned_so_far` mutated linearly across `if` into `else` (and `try` into `except`), causing `if cond: raw = 1\nelse:\n    x = raw("@time")` to falsely treat `raw` as already assigned in the `else` branch.
   - **Comprehension `NamedExpr` (`:=`)**: `[raw := i for i in range(3)]` inside a function bound `raw` in `comp_scope` instead of the nearest enclosing non-comprehension scope (PEP 572).

---

## 2. L2 — Lexical-Scope Rules & Implementation

### 2.1 Scope-Aware `is_content_shadowed()` & Per-Function Rendering
- **Module scope (`FunctionProgram` / `StructuredProgram`)**:
  - `content` is shadowed at module scope if:
    - `"content"` is in `program.defined_variables` (when set, e.g., `StructuredProgram`), OR
    - any top-level `FunctionDef` has `name == "content"` (`def content(...):`), OR
    - any statement in `global_statements` (or `StructuredProgram.body`) binds `"content"` in module scope (`AssignNode`, `CallNode`, nested `FunctionDef.name == "content"`, or `InstructionNode`/`UnstructuredNode` destinations via `get_instruction_dest_vars()`), WITHOUT crossing into `FunctionDef` parameter lists or bodies.
  - **Conservative MLOG global-variable guard**: if any `FunctionDef` writes `"content"` in its body AND module `global_statements` or an unshadowed `FunctionDef` reads `"content"` as a variable (`VariableExpr` / `CallExpr` / `InstructionNode` / `UnstructuredNode` reads), module scope conservatively treats `content` as shadowed so an MLOG global variable `content` is never mixed with `from mlog import content`.
- **Function scope (`FunctionDef`)**:
  - `is_content_shadowed(func)` returns `True` if `func.name == "content"`, `"content" in func.param_names`, or `_nodes_define_content(func.body)` (current scope only).
  - [`FunctionDef.to_python()`](../../../mlog/decompiler/function_ir.py#L78-L98) and [`SourceMapEmitter.emit_node()`](../../../mlog/decompiler/sourcemap.py#L473-L505) enter `content_aware_render_context(False)` for a function's body whenever `is_content_aware_render()` is `True` and `is_content_shadowed(func)` is `True`. Enclosing shadowing (module or outer `FunctionDef`) propagates naturally via `ContextVar` nesting.

### 2.2 `_DSLSymbolASTVisitor` Scope Refinements (`mlog/decompiler/dsl_symbols.py`)
- Added `is_comprehension: bool = False` to `_LexicalScope`; `visit_NamedExpr` binds `ast.Name` targets in the nearest enclosing non-comprehension scope on `scope_stack`.
- Added `visit_If`, `_visit_try_stmt` (`visit_Try`, `visit_TryStar`), and `visit_AugAssign` to isolate mutually-exclusive module-level branch bindings (`then` vs `else`, `try`/`else` vs `except` handlers) while preserving sequential module assignment semantics and all function/class/`global`/`nonlocal`/lambda/comprehension rules.

---

## 3. L3 — Profiling & AST Traversal Optimization

### 3.1 Baseline Profile (`50x large_py_ast`, `1,191` AST nodes)
- `ast.NodeVisitor.generic_visit`: `27,250`–`28,250` calls (`~0.116s`–`0.122s` self time, `~0.435s`–`0.521s` cumtime)
- `ast.NodeVisitor.visit`: `44,900` calls (`~0.094s`–`0.097s` self time)
- `ast.iter_fields`: `73,200`–`77,200` calls
- `getattr`: `90,850`–`93,850` calls; `isinstance`: `93,800`–`99,800` calls
- Pre-optimization total calls (`50x`): `384,501` calls (`0.442s`).

### 3.2 Implemented Optimization (`mlog/decompiler/dsl_symbols.py`)
- Replaced `ast.NodeVisitor.visit()` / `generic_visit()` reflection on standard Python AST nodes with a module-level `_AST_DISPATCH: Dict[type, Callable[[_DSLSymbolASTVisitor, Any], None]]` table in `_DSLSymbolASTVisitor.visit(node)`:
  - Direct field traversal for statements and expressions (`Module`, `Expr`, `Assign`, `AugAssign`, `AnnAssign`, `NamedExpr`, `Return`, `If`, `While`, `For`/`AsyncFor`, `With`/`AsyncWith`, `Try`/`TryStar`, `ExceptHandler`, `FunctionDef`/`AsyncFunctionDef`, `Lambda`, `ClassDef`, `ListComp`/`SetComp`/`GeneratorExp`/`DictComp`, `BinOp`, `BoolOp`, `Compare`, `UnaryOp`, `Call`, `Attribute`, `Subscript`, `Slice`, `IfExp`, `JoinedStr`, `FormattedValue`, `List`/`Tuple`/`Set`/`Dict`, `Starred`, `Await`, `Yield`/`YieldFrom`, `Delete`, `Raise`, `Assert`).
  - Leaf no-op dispatch (`_visit_noop`) for `Constant`, `Pass`, `Break`, `Continue`, `Import`, `ImportFrom`, `Load`, `Store`, `Del` (skipping operator/context child nodes in `BinOp`/`Compare`/`BoolOp`/`UnaryOp`/`Attribute`/`Call` keywords).
  - Unlisted/rare node types fall back cleanly to `super().visit(node)` (`ast.NodeVisitor.generic_visit`), and all `visit_*` methods remain intact for direct callers.

### 3.3 Repeatable A/B Benchmark Results (Termux Linux `aarch64`, Python `3.14.10`)
Protocol: `5` warmups, `40` timed runs via `time.perf_counter()` (median ms), `tracemalloc` peak traced heap (KiB), and `cProfile` (`50x large_py_ast`), comparing `ast.NodeVisitor.visit` vs direct `_AST_DISPATCH` on the identical ASTs and visitor logic:

| Workload | AST Nodes | Before (ms) | After (ms) | Speedup | Before Peak (KiB) | After Peak (KiB) |
| :--- | ---: | ---: | ---: | :---: | ---: | ---: |
| `small_straight` | 27 | 0.067 | **0.016** | **-75.7%** | 3.16 | **1.53** |
| `large_branchy` | 617 | 1.419 | **0.305** | **-78.5%** | 11.80 | **8.68** |
| `large_functions` | 567 | 1.235 | **0.322** | **-74.0%** | 20.12 | **18.01** |
| `large_unstructured` | 1,910 | 5.626 | **1.288** | **-77.1%** | 3.74 | **2.40** |
| `large_py_ast` | 1,191 | 2.752 | **0.641** | **-76.7%** | 27.06 | **25.41** |

- `cProfile` (`50x large_py_ast`): total calls dropped `384,501 → 131,401` (**-65.8%** vs pre-L baseline); `ast.NodeVisitor.generic_visit`, `ast.iter_fields`, and `getattr` calls dropped to **0**.

---

## 4. L4 — Verification Results

- **Milestone L Unit & JVM Suites**:
  - `python3 -m unittest tests/test_milestone_l_scope.py tests/test_milestone_l_jvm.py -v` → **16 / 16 Pass** (`8.435s`; 14 pure-Python scope/traversal + 2 Mindustry `v160.7` JVM round-trip tests).
- **Corpus Parity & AST Visitor Equivalence**:
  - Verified all **32** `.mlog` corpus files (`9` with intentional `UnstructuredNode` fallbacks) across `content_aware=(False, True)` and `debug=(False, True)`: **100%** `decompile == decompile_with_source_map` parity, `ast.parse()` validity, and 100% `collect_free_names()` equivalence between `_DSLSymbolASTVisitor` and `ast.NodeVisitor.visit`.
- **Full Fast Suite**:
  - `python3 run_tests.py --fast` → **1408 / 1408 Pass** (`Skipped: 0 | Failures: 0 | Errors: 0`, `163.25s`).
- **Full Suite (Fast + Mindustry `v160.7` JVM)**:
  - `python3 run_tests.py --all` → **2113 / 2113 Pass** (`Skipped: 0 | Failures: 0 | Errors: 0`, `636.70s`).
- **`mlog/` ↔ `src/` Mirror Consistency**:
  - `diff -rq -x '__pycache__' mlog src` → **0** unexpected differences (all mirrored compiler/decompiler modules are byte-for-byte identical).
- **Constraints Preserved**:
  - `AGENTS.md` untouched, compiler behavior & `optimize=False` defaults unchanged, public APIs unchanged, no git staging/commit/push performed.
