# Milestone I — Lexical-Scope-Aware DSL Symbol Resolution & SourceMap Single-Pass Emission

- **Date**: 2026-12-22
- **Baseline**: `main` at `0a7e914` + uncommitted Milestone G & H working tree
- **Modules Modified**:
  - `mlog/decompiler/dsl_symbols.py` / `src/decompiler/dsl_symbols.py` (synchronized byte-for-byte)
  - `mlog/decompiler/sourcemap.py` / `src/decompiler/sourcemap.py` (synchronized byte-for-byte)
  - `run_tests.py` (registered `test_milestone_i_jvm` in `JVM_TEST_MODULES`)
- **Test Suites Added**:
  - `tests/test_milestone_i_lexical_scope.py` (8 pure-Python regression test methods)
  - `tests/test_milestone_i_jvm.py` (3 Mindustry `v160.7` JVM differential tests)

---

## 1. Root Cause (I1)

Two file-wide symbol suppression bugs existed in `mlog/decompiler/dsl_symbols.py`:

1. **`_DSLSymbolASTVisitor` used a single flat `defined_names` set across the entire file**:
   - `visit_FunctionDef` inserted the function name and every parameter (`args`, `vararg`, `kwarg`, `kwonlyargs`) into `self.defined_names`, and `visit_Name` inserted every `ast.Store` assignment target anywhere in the file into the same `self.defined_names` set.
   - `extract_dsl_symbols_from_ast()` then computed `(visitor.used_names - visitor.defined_names) & DSL_SYMBOLS`.
   - Consequently, a function parameter or local variable sharing a DSL name (e.g., `def f(raw): return raw + 1` or `def f(): Items = 5`) globally suppressed `raw` or `Items` for unrelated module-level statements (`t = raw("@time")`, `printchar(Items.copper)`) and sibling functions in both `decompile()` and `decompile_with_source_map()`.
2. **`collect_used_dsl_symbols()` flattened function parameters and local assignments into a file-wide `defined_vars` set**:
   - `_collect_defined_vars(functions, defined_vars)` walked into every `FunctionDef` and added all parameter names and local `AssignNode`/`CallNode` targets into the same `defined_vars` set used for module-level `global_statements`.
   - As a result, a parameter or local named `Items` or `null` inside a function suppressed `VariableExpr("Items.copper")` or `VariableExpr("null")` at module level or in sibling functions.

---

## 2. Scope-Resolution Design & Supported Lexical Behavior (I2)

Implemented minimal, Python-faithful lexical-scope resolution in `mlog/decompiler/dsl_symbols.py` (`src/decompiler/dsl_symbols.py`) without building a full compiler symbol table:

### 2.1 AST Visitor (`_DSLSymbolASTVisitor` & `_LexicalScope`)
Each lexical scope (`_LexicalScope`) tracks `param_names`, `assigned_names`, `used_names`, `global_names`, `nonlocal_names`, `children`, `is_module`, and `is_class`:

- **Module scope**:
  - Top-level statements execute sequentially (`assigned_so_far`), so a reference before a top-level binding (e.g. `raw = raw("@time")` or `def raw(x=raw("@time")):`) remains free and imports `raw`, whereas references after a top-level binding (`raw = 5; x = raw + 1`) are shadowed.
  - All module-level bindings (`def`, `class`, assignments, and `global`-assigned names inside functions) populate `module_bound`, which is visible to child function scopes regardless of declaration order.
- **Function / Lambda scopes**:
  - Decorators, parameter default values, annotations, and return annotations are visited in the **enclosing** scope before binding the function name.
  - Parameter names (`posonlyargs`, `args`, `kwonlyargs`, `vararg`, `kwarg`) and local assignments anywhere inside the function body (including inside nested `if` / `while` / `for` control flow) bind strictly within that function's scope and its nested child functions (unless declared `global` or `nonlocal`).
  - Sibling functions and module-level statements never inherit another function's parameters or local variables.
- **Nested functions & `ClassDef`**:
  - Child scopes resolve free names against `enclosing_bound` accumulated along their lexical parent chain.
  - `ClassDef` scopes have `is_class=True`, so class-body attributes do not leak into nested methods' enclosing lexical scope (matching Python's LEGB rule).
  - `global` names resolve directly against `module_bound`; `nonlocal` names resolve against `enclosing_bound`.
- **Assignment evaluation order**:
  - `Assign`, `AnnAssign`, `NamedExpr`, `For`/`AsyncFor`, and `With`/`AsyncWith` visit RHS/iterator/context expressions before LHS binding targets so self-shadowing expressions like `raw = raw("@time")` evaluate the RHS first.

### 2.2 IR Symbol Collection (`collect_used_dsl_symbols`)
- Replaced the file-wide `_collect_defined_vars(functions, ...)` aggregation with `_collect_scope_defined_vars()`, which collects `AssignNode.target`, `CallNode.target`, and `FunctionDef.name` in the current IR scope without crossing into nested `FunctionDef` bodies.
- Each `FunctionDef` evaluates its body with `fn_bound = module_bound | set(func.param_names) | fn_locals`, while `global_statements` / `body` evaluate with `module_bound`.
- Both `DSL_SYMBOLS` vs `MLOG_EXPORTS` separation and existing handling of `main`, `compile_py`, `content`, `null`, `raw`, deduplication, and alphabetical import ordering are preserved.

---

## 3. SourceMap Duplicate-Render Investigation & Optimization (I4)

### 3.1 Baseline Findings
Prior to Milestone I4, `SourceMapEmitter.emit_program()` (`mlog/decompiler/sourcemap.py`) performed three redundant passes:
1. Called `program.to_python(debug=False, content_aware=effective_content_aware)` to produce `rendered_preview`, which itself called `is_content_shadowed()`, rendered every IR node to strings, ran `get_required_dsl_imports()` (including `ast.parse()`), and prepended the import header.
2. Called `get_required_dsl_imports(program, rendered_body=rendered_preview)` a **second** time, repeating `collect_used_dsl_symbols()`, `ast.parse()`, and `_DSLSymbolASTVisitor`.
3. Called `_emit_program_body()` to walk and render every IR node again to construct `self.lines` and `self.mappings`.

### 3.2 Implemented Single-Pass Reuse
`SourceMapEmitter.emit_program()` now emits the body once first via `_emit_body_nodes(program, FunctionProgram)` inside `content_aware_render_context(effective_content_aware)`, derives imports once using `get_required_dsl_imports(program, rendered_body="\n".join(self.lines[body_start_line_idx:]))`, and—when `header` is non-empty—inserts `[header, ""]` at `body_start_line_idx` and shifts `mapping.python_line += 2` and `mapping.python_end_line += 2` for `self.mappings[mapping_start_idx:]`.

This preserves bit-for-bit identical Python output, `SourceMap` address mappings, `debug=True` `# mlog[...]` alignment (`ast.parse()` ignores comments), `content_aware` behavior, alphabetical import ordering, and `UnstructuredNode` preservation.

### 3.3 Benchmark Methodology & Results
- **Environment**: Linux `aarch64` (Termux), Python `3.14.10`.
- **Methodology**: Compiled 5 representative workloads (`small_straight`, `small_functions`, `large_branchy`, `large_functions`, `large_unstructured`) to MLOG, decompiled once to `FunctionProgram`, ran 2 warmup iterations followed by `40` timed runs (`<50` instrs) or `15` timed runs (`>=50` instrs) using `time.perf_counter()` (median ms), measured peak traced heap memory via `tracemalloc`, and profiled call counts via `cProfile` (`15` iterations).

| Workload | Instrs | `to_python` (ms) | Before `emit` (ms) | After `emit` (ms) | Speedup | Before `emit_dbg` (ms) | After `emit_dbg` (ms) | Before Peak (KiB) | After Peak (KiB) |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `small_straight` | 5 | 0.624 → 0.458 | 1.191 | 0.628 | **-47.3%** | 1.112 | 0.603 | 40.5 | 41.5 |
| `small_functions` | 11 | 0.433 → 0.384 | 1.111 | 0.576 | **-48.2%** | 1.087 | 0.603 | 40.1 | 41.6 |
| `large_branchy` | 423 | 26.516 → 23.177 | 62.012 | 32.762 | **-47.2%** | 63.861 | 34.304 | 1703.6 | 1866.9 |
| `large_functions` | 197 | 7.894 → 7.570 | 18.826 | 10.470 | **-44.4%** | 19.556 | 10.950 | 523.2 | 572.5 |
| `large_unstructured` | 480 | 36.055 → 34.393 | 92.002 | 53.008 | **-42.4%** | 93.219 | 55.442 | 2469.4 | 2793.6 |

`cProfile` (`15` iterations):
- `large_branchy`: total function calls dropped `1,647,796 → 698,086` (**-57.6%**); `get_required_dsl_imports` / `ast.parse` calls dropped `30 → 15` (**-50.0%**); cumulative profiled time dropped `2.056s → 0.998s` (**-51.5%**).
- `large_functions`: total function calls dropped `537,121 → 227,806` (**-57.6%**); cumulative profiled time dropped `0.687s → 0.339s` (**-50.7%**).
- Peak heap memory increased modestly (`+9.6%` on `large_branchy`, `+13.1%` on `large_unstructured`) because `self.mappings`, `self.lines`, and the transient `rendered_body` / AST coexist briefly during header resolution.

---

## 4. Regression & JVM Verification (I3)

- **Pure-Python Regression Suite (`tests/test_milestone_i_lexical_scope.py`, 8 tests)**:
  - Function parameters (`raw`, `Items`, `null`, `sensor`) alongside module-level DSL references (`raw("@time")`, `printchar @copper`, IR `VariableExpr`/`CallExpr`).
  - Local variable shadowing inside functions (with and without module-level DSL uses).
  - Nested functions (outer shadow, inner shadow, sibling shadow, `global`, `nonlocal`, `ClassDef` non-enclosure, default arg evaluation, self-assignment `raw = raw("@time")`, nested `FunctionDef` IR).
  - Multiple functions with distinct shadowing behavior and nested `if`/`while`/`for` control flow.
  - User-defined function collisions (`main`, `compile_py`, `sensor`, `wait`, `content`, `null`, `beta`, and MLOG-decompiled `def raw`).
  - Parity between `decompile()` and `decompile_with_source_map()` (`debug=False/True`, `content_aware=False/True`), empty-program handling, `UnstructuredNode` preservation, `ast.parse()`, `compile()`, and `compile_py(..., allow_functions=True, validate=True)`.
- **Mindustry `v160.7` JVM Differential Suite (`tests/test_milestone_i_jvm.py`, 3 tests)**:
  - Verified runtime parity (`vars`, `text_buffer`, `halted`) across `decompile_with_source_map()` → `compile_py()` round-trips for parameter/local `raw` alongside module `raw("@copper")`, parameter `Items` alongside `printchar @copper` (`content_aware=False/True`), and user-defined `def sensor`/`def main` with `print`/`stop`.
- **Full Suite & Sync Verification**:
  - `python3 -m unittest tests/test_milestone_i_lexical_scope.py tests/test_milestone_i_jvm.py -v` → **11 / 11 Pass** (`4.582s`)
  - `python3 run_tests.py --fast` → **1371 / 1371 Pass** (`127.88s`)
  - `python3 run_tests.py --jvm` → **696 / 696 Pass** (`216.75s`)
  - `python3 run_tests.py --all` → **2067 / 2067 Pass** (`398.70s`)
  - `mlog/` ↔ `src/` byte-for-byte mirror check → **Pass** (all mirrored modules identical; only intentional package entrypoints/shims/stubs differ)
  - `python3 tools/build_harness.py --test` → **Pass**
  - `python3 tests/test_agent_memory.py -v` → **Pass**

---

## 5. Remaining Limitations & Recommended Next Milestone

- **Remaining Limitations**:
  - `is_content_shadowed()` (`mlog/decompiler/content_resolver.py`) intentionally remains program-wide so a local/parameter named `content` disables `content_aware` resolution globally rather than mixing `content.*` and `raw("@...")` across scopes.
  - At the compiler level (`mlog/compiler.py`), `raw(...)` calls are intercepted unconditionally as an intrinsic before user-function lookup (`compile_raw_value()`), so Python source defining `def raw(x): ...` and calling `raw(5)` cannot be compiled via `compile_py`, even though decompiling MLOG with a recovered `def raw(x):` function succeeds without emitting `from mlog import raw`.
  - `_DSLSymbolASTVisitor` still uses `ast.NodeVisitor.generic_visit()` reflection (`~57%` of `extract_dsl_symbols_from_ast()` time in `cProfile`) rather than a custom `type(node)` dispatch table; left simple per Milestone I scope.
  - Uncommitted Milestones G, H, and I remain in the working tree per repository Git policy.
- **Recommended Next Milestone**:
  - Review and commit Milestones G, H, and I on `main` (keeping `docs/COMPILER_PERFORMANCE_AUDIT.md` separate unless intended).
  - Next engineering focus: **Compiler lowering optimization (`Compiler.compile_expr` / `compile_call`)** or replacing `ast.NodeVisitor.generic_visit()` in `_DSLSymbolASTVisitor` if decompiler AST extraction becomes a hotspot.
