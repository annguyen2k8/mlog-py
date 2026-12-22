# Milestone G1 — Direct Type-Dispatched `ASTValidator` Optimization

- **Date**: 2026-12-21
- **Baseline**: `main` at `0a7e914` (`feat(decompiler): complete control-flow and frontend optimization milestones`)
- **Modules Modified**:
  - `mlog/parser.py` / `src/parser.py` (synchronized byte-for-byte)
- **Test Suites Added**: `tests/test_milestone_g_frontend.py` (5 test methods)

---

## 1. Profiling Methodology

We profiled `ASTValidator` (`mlog/parser.py`) and end-to-end `compile_py(..., optimize=False)` / `compile_py(..., optimize=True)` across 10 workloads:
- Synthetic stress workloads:
  - `large_branchy` (3,449 AST nodes; 60 branchy `if/else` blocks with arithmetic, modulo, bitwise ops, and intrinsics)
  - `temp_heavy_30` (1,337 AST nodes; 30 deep arithmetic/bitwise temporary-generating expressions)
  - `func_heavy_10fn` (552 AST nodes; 10 user functions + `IntEnum` + calls)
  - `raw_heavy_120` (603 AST nodes; 120 `raw()` calls)
  - `enum_heavy_50` (219 AST nodes; 50 `IntEnum` members)
  - `misc_workload` (126 AST nodes; `BlockArray`, `for/range/continue`, `ulocate.building`, `draw.*`, f-string `print`)
- Repository examples: `examples/compiler/{aug_assign,unit_operations,functions,arithmetic}.py`.

**Protocol**: 5 warmup iterations followed by 25 timed iterations (`time.perf_counter()`, median ms), `cProfile` (`30x` `ASTValidator.visit` on `large_branchy`, `temp_heavy_30`, and `func_heavy_10fn`), and `tracemalloc` peak heap measurement.

---

## 2. Baseline Bottlenecks

Before G1, `ASTValidator` inherited `ast.NodeVisitor.visit()` and `ast.NodeVisitor.generic_visit()`:

1. **Dynamic string-concatenated visitor lookup (`ast.NodeVisitor.visit`)**:
   - Every visited AST node computed `'visit_' + node.__class__.__name__` and called `getattr(self, method, self.generic_visit)`.
   - On `30x large_branchy`, `ast.NodeVisitor.visit` ran `95,850` times (`1.212s` cumtime).
2. **Reflection-based child iteration (`ast.NodeVisitor.generic_visit` / `ast.iter_fields`)**:
   - `ASTValidator.generic_visit` ran `92,070` times (`1.208s` cumtime), delegating `54,240` calls to `ast.NodeVisitor.generic_visit` -> `184,260` calls to `ast.iter_fields`, `322,830` `isinstance` calls, and `225,870` `getattr` calls.
   - `visit_Name` (`14,430` calls) and `visit_Constant` (`14,520` calls) called `self.generic_visit(node)` on leaf expressions, inspecting `ast.Load`/`ast.Store` contexts and `Constant.value`/`kind` via `ast.iter_fields`.
   - `visit_BinOp` and `visit_Compare` traversed every operator node (`Add`, `Sub`, `Lt`, etc.) through `visit()` -> `generic_visit()`.
   - `visit_Name` called `self.constant_registry.has_namespace(node.id)` even when no `IntEnum` namespaces were defined (`14,430` calls on `large_branchy`).

---

## 3. Implemented Optimization

In `mlog/parser.py` (and `src/parser.py`):
- Replaced generic `ast.NodeVisitor` traversal on hot paths with direct `type(node)` dispatch in `ASTValidator`:
  - `visit(node)` dispatches directly on `type(node)` via `_EXPR_DISPATCH_TYPES`, `_STMT_DISPATCH_TYPES`, `_LEAF_NODE_TYPES`, and `allow_functions` argument nodes (`ast.arguments`, `ast.arg`), falling back to `_reject_unsupported(node)` for any unknown or unsupported AST node.
  - Added `_validate_stmts()`, `_validate_stmt()`, and `_validate_expr()` with direct attribute access (`node.test`, `node.body`, `node.orelse`, `node.left`, `node.right`, `node.comparators`, `node.ops`, `node.values`, `node.operand`).
  - Validated `BinOp`, `UnaryOp`, `Compare`, `BoolOp` operators and `Name.ctx` in `O(1)` via `frozenset` membership checks (`_ALLOWED_AUGASSIGN_OPS`, `_ALLOWED_UNARYOP_TYPES`, `_ALLOWED_CMPOP_TYPES`, `_ALLOWED_BOOLOP_TYPES`, `_ALLOWED_CTX_TYPES`) without traversing leaf operator/context AST nodes, while calling `_reject_unsupported()` if a disallowed operator (such as `ast.MatMult`, `ast.In`, `ast.NotIn`) or context (`ast.Del`) appears.
  - Short-circuited `ast.Constant` (checking only `Ellipsis`) and `ast.Name` (checking `self._constant_namespaces` only when non-empty and validating `node.ctx`).
  - Preserved full nested validation in `visit_FunctionDef` (parameter annotations, `decorator_list`, `returns`, and Python 3.12+ `type_params`) and kept all `visit_*` methods intact for direct caller compatibility.
  - Replaced `self.visit(...)` inside `visit_Assign`, `visit_AugAssign`, `visit_Subscript`, `visit_For`, `visit_Call`, `visit_Expr`, `visit_Return`, `visit_JoinedStr`, and `visit_FormattedValue` with direct `_validate_expr` / `_validate_stmts` calls.

---

## 4. Before / After Benchmarks (5 warmups, 25 runs median)

### 4.1 `ASTValidator` & End-to-End Compilation Latency (Host-Side Only)

| Workload | Nodes | `ASTVal` Before (ms) | `ASTVal` After (ms) | `ASTVal` Delta | `Tot(F)` Before -> After (ms) | `Tot(T)` Before -> After (ms) | `ValPeak` (KiB) |
| :--- | ---: | ---: | ---: | :---: | :---: | :---: | :---: |
| `large_branchy` | 3,449 | 10.990 | **1.688** | **-84.6%** | 43.782 -> **30.037 (-31.4%)** | 70.409 -> **52.859 (-24.9%)** | 7.2 -> **2.1** |
| `temp_heavy_30` | 1,337 | 4.228 | **0.647** | **-84.7%** | 16.843 -> **11.564 (-31.3%)** | 27.138 -> **20.476 (-24.5%)** | 7.4 -> **2.1** |
| `func_heavy_10fn` | 552 | 1.745 | **0.410** | **-76.5%** | 9.231 -> **6.932 (-24.9%)** | 12.116 -> **9.788 (-19.2%)** | 5.1 -> **2.7** |
| `raw_heavy_120` | 603 | 1.972 | **0.914** | **-53.7%** | 7.252 -> **5.710 (-21.3%)** | 7.107 -> **5.646 (-20.6%)** | 5.6 -> **2.1** |
| `enum_heavy_50` | 219 | 0.401 | 0.371 | -7.5% | 1.657 -> 1.611 (-2.8%) | 1.762 -> 1.567 (-11.1%) | 5.1 -> 5.1 |
| `misc_workload` | 126 | 0.390 | **0.141** | **-63.8%** | 2.054 -> 1.840 (-10.4%) | 3.260 -> 2.802 (-14.0%) | 3.9 -> **2.6** |
| `ex_aug_assign` | 167 | 0.280 | **0.101** | **-63.9%** | 2.223 -> 1.833 (-17.5%) | 3.632 -> 3.245 (-10.7%) | 3.6 -> **2.1** |
| `ex_unit_operations` | 157 | 0.396 | **0.186** | **-53.0%** | 2.463 -> 2.032 (-17.5%) | 3.339 -> 2.802 (-16.1%) | 5.2 -> **2.6** |
| `ex_functions` | 31 | 0.108 | **0.033** | **-69.4%** | 0.859 -> 0.839 (-2.3%) | 1.063 -> 0.900 (-15.3%) | 3.4 -> **2.1** |
| `ex_arithmetic` | 44 | 0.125 | **0.032** | **-74.4%** | 0.736 -> 0.447 (-39.3%) | 1.114 -> 0.975 (-12.5%) | 3.9 -> **2.1** |

*(Note: All timing measurements reflect host-side Python compilation speed only; generated MLOG output and target-side Mindustry runtime execution are unchanged.)*

### 4.2 `cProfile` (`30x` `ASTValidator`)

| Workload | Total Time (s) | Total Function Calls | `ast.iter_fields` Calls |
| :--- | :---: | :---: | :---: |
| `large_branchy` | 1.214 -> **0.170 (-86.0%)** | 1,060,651 -> **90,781 (-91.4%)** | 184,260 -> **0** |
| `temp_heavy_30` | 0.464 -> **0.061 (-86.9%)** | 417,661 -> **30,421 (-92.7%)** | 72,450 -> **0** |
| `func_heavy_10fn` | 0.183 -> **0.045 (-75.4%)** | 159,601 -> **31,291 (-80.4%)** | 25,980 -> **0** |

---

## 5. Semantic & Diagnostic Verification

- Preserved exact `CompileError` messages and `(line, col)` locations across unsupported statements/expressions (`list`, `dict`, `set`, `tuple`, `lambda`, `MatMult`, `In`, `NotIn`, `AnnAssign`, `Delete`, `NamedExpr`, `FunctionDef`/`Return` with `allow_functions=False`, `Ellipsis` in expression context, `TypeVar` `type_params`, invalid decorators/annotations, f-string errors, and standalone `IntEnum` namespace usage).
- Preserved `compile_py(..., optimize=False)` default.
- Verified in `tests/test_milestone_g_frontend.py`.
