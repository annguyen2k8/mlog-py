# Milestone F2 — Compiler Frontend Profiling (`SourceLocation` & `ConstantFolder`)

- **Date**: 2026-12-21
- **Baseline**: `main` (`d3111f1` + preserved Milestone D & Milestone E changes)
- **Environment**: Linux `aarch64` (Termux), `Python 3.14.10`, `OpenJDK 21.0.13.1`
- **Modules Modified**:
  - `mlog/errors.py` / `src/errors.py` (synchronized byte-for-byte)
  - `mlog/parser.py` / `src/parser.py` (synchronized byte-for-byte)
  - `mlog/compiler.py` / `src/compiler.py` (synchronized byte-for-byte)
- **Test Suites Added**: `tests/test_milestone_f_frontend_perf.py` (7 tests)

---

## 1. Profiling Methodology (F2.1)

We profiled `compile_py(..., optimize=False)` and `compile_py(..., optimize=True)` across 11 workloads:
- Milestone C/D/E benchmarks: `large_branchy` (2,083 AST nodes / 480 emitted lines), `temp_heavy_30` (921 AST nodes / 212 emitted lines), `func_heavy_10fn` (580 AST nodes / 142 emitted lines, 10 functions + `IntEnum`), `raw_heavy_120`, `enum_heavy_50` (50 `IntEnum` members).
- Representative small programs: `small_arith`, `small_branch`.
- Repository examples: `examples/compiler/{aug_assign,unit_operations,functions,arithmetic}.py`.

**Protocol**: 5 warmup iterations + 25 timed iterations (`time.perf_counter()`, median ms), per-stage breakdown (`ast.parse`, `ASTValidator`, `Compiler.compile`, `ConstantFolder` [`fold_constants`], lowering [`fold_constants=False`], `Emitter.emit`, `MlogValidator.validate_ir`), `cProfile` (`30x` on `large_branchy`, `temp_heavy_30`, `func_heavy_10fn`), `get_loc` call/unique-node counters, and `tracemalloc` peak heap measurement.

---

## 2. Baseline Findings (`SourceLocation` & `ConstantFolder`)

### 2.1 `SourceLocation` / `get_loc` Bottlenecks (F2.2)
1. **Eager unused `self.loc(expr)` allocations**:
   - `Compiler.compile_expr()` called `loc = self.loc(expr)` unconditionally at entry, before dispatching to `ast.Constant` or `ast.Name`. When `target_dest is None` (420 `Constant` and 240 `Name` operands in `large_branchy`), `SourceLocation` was constructed and immediately discarded unless an error was raised.
   - `Compiler.format_intrinsic_arg()` called `loc = self.loc(arg)` unconditionally at entry (`240` calls in `large_branchy`), even though `loc` was never referenced anywhere in the function.
   - `Compiler.compile_condition()` called `self.loc(test)` eagerly even on `UnaryOp(Not)` and `BoolOp(And/Or)` branches that did not emit a label with `loc`.
   - `ast.Call`, `ast.Attribute`, `ast.IfExp` triggered duplicate `self.loc(expr)` calls in `compile_expr()` before delegating to `compile_call()`, `compile_attribute()`, or `compile_if_exp()`.
   - On `large_branchy`, `get_loc` was called **1,440 times** across 1,200 unique AST nodes (`1.20x` ratio) for only 480 emitted instructions (`0.401s` cumtime in `30x` `cProfile`).
2. **`get_loc()` reflection & `SourceLocation` `__dict__` overhead**:
   - `SourceLocation` lacked `slots=True` (allocating per-instance `__dict__`).
   - `get_loc()` performed 4 `getattr()` calls per invocation even though parsed `ast.expr`/`ast.stmt` nodes always carry `lineno`, `col_offset`, `end_lineno`, `end_col_offset`.

### 2.2 `ConstantFolder` Bottlenecks (F2.3)
1. **`ast.NodeTransformer.generic_visit` reflection overhead (`14.382 ms` on `large_branchy`, 52.9% of `Compiler.compile`)**:
   - `30x large_branchy` `cProfile` showed `ast.NodeTransformer.generic_visit` consuming **`1.272s` cumtime (`32.1%` of total compile time, `82,920` calls)**, invoking `ast.iter_fields` (`356,880` calls) and `getattr` (`578,340` calls) on every node.
   - **66.7%–72.3%** of all nodes visited by `ConstantFolder` (`1,922 / 2,764` in `large_branchy`, `638 / 883` in `temp_heavy_30`, `392 / 588` in `func_heavy_10fn`, `366 / 525` in `enum_heavy_50`) were leaf/operator/context nodes (`Constant`, `Name`, `Load`, `Store`, `Add`, `Sub`, `Mult`, etc.) that can never fold.
   - `enum_heavy_50` spent `2.609 ms` out of `2.983 ms` (`87.5%`) walking `class E(IntEnum):` definitions that `extract_int_enums()` already evaluated and `Compiler.compile_stmt()` skips.
2. **`ast.copy_location()` and `_extract_const_val()` overhead**:
   - `ast.copy_location()` looped over `_attributes` with `getattr`/`setattr` on every folded constant.
   - `_extract_const_val()` ran `isinstance` chains before rejecting `ast.Name` and compound nodes.

---

## 3. Implemented Optimizations

1. **`SourceLocation` `slots=True` (`mlog/errors.py`) & Fast `get_loc()` (`mlog/parser.py`)**:
   - Added `slots=True` to `@dataclass(frozen=True, slots=True)` on `SourceLocation`.
   - Updated `get_loc()` to read `node.lineno`, `node.col_offset`, `node.end_lineno`, `node.end_col_offset` directly inside `try ... except AttributeError:`, falling back to the exact `getattr()` defaults on synthetic AST nodes missing coordinates.
2. **Scoped / Lazy `self.loc()` in `Compiler` (`mlog/compiler.py`)**:
   - Removed eager `loc = self.loc(expr)` at the top of `compile_expr()`, dead `loc = self.loc(arg)` in `format_intrinsic_arg()`, and eager `loc = self.loc(test)` in `compile_condition()`.
   - Added `error_node: Optional[ast.AST] = None` to `format_constant()` so un-targeted constant literals only allocate a `SourceLocation` if an error (`CompileError`) is actually raised.
   - Eliminated duplicate `self.loc()` calls before `compile_call()`, `compile_attribute()`, and `compile_if_exp()`.
3. **Direct Type-Dispatched `ConstantFolder` (`mlog/compiler.py`)**:
   - Replaced `ast.NodeTransformer.generic_visit` traversal on supported statement and expression nodes with direct `type(node)` dispatch (`_fold_stmts`, `_fold_stmt`, `_fold_expr`), short-circuiting `ast.Constant`/`ast.Name` and skipping `ClassDef`/`Import`/`ImportFrom`/`Pass`/`Break`/`Continue` while folding `Assign`/`AugAssign` `Subscript` target slices, `Call` args/keywords, `JoinedStr`/`FormattedValue`, and all expressions.
   - Replaced `ast.copy_location` with `_make_const_node()` (direct coordinate copy with `ast.copy_location` fallback).
   - Updated `_extract_const_val()` to dispatch on `type(node) is ast.Constant` / `ast.UnaryOp`.
   - Kept `ConstantFolder` as an `ast.NodeTransformer` subclass with `visit_Module`, `visit_Attribute`, `visit_UnaryOp`, `visit_BinOp`, `visit_Compare`, `visit_BoolOp`, and `visit_IfExp` delegating to `_fold_*` so standalone `ConstantFolder().visit(expr)` callers keep full compatibility and speedups.

---

## 4. Before / After Benchmarks (`5` warmups, `25` runs median)

### 4.1 End-to-End Compile Time & Per-Stage Breakdown (ms)

| Workload | `Tot(F)` Before | `Tot(F)` After | Delta (`F`) | `Tot(T)` Before | `Tot(T)` After | Delta (`T`) | `CmpIR` Before -> After | `Fold` Before -> After | `Lower` Before -> After | Peak KiB |
| :--- | ---: | ---: | :---: | ---: | ---: | :---: | :---: | :---: | :---: | ---: |
| `large_branchy` | 50.891 | **34.028** | **-33.1%** | 69.920 | **45.318** | **-35.2%** | 27.193 -> **12.140 (-55.4%)** | 14.382 -> **2.980 (-79.3%)** | 15.838 -> **10.549 (-33.4%)** | 1431.6 -> 1431.6 |
| `temp_heavy_30` | 15.225 | **9.229** | **-39.4%** | 18.811 | **14.958** | **-20.5%** | 8.331 -> **2.972 (-64.3%)** | 3.232 -> **0.463 (-85.7%)** | 4.164 -> **2.572 (-38.2%)** | 400.4 -> 400.4 |
| `func_heavy_10fn` | 11.443 | **8.121** | **-29.0%** | 15.082 | **11.192** | **-25.8%** | 7.725 -> **3.296 (-57.3%)** | 2.101 -> **0.417 (-80.2%)** | 4.138 -> **3.205 (-22.5%)** | 275.9 -> 275.9 |
| `raw_heavy_120` | 8.198 | **6.325** | **-22.8%** | 8.416 | **7.106** | **-15.6%** | 4.084 -> **1.415 (-65.4%)** | 1.671 -> **0.314 (-81.2%)** | 2.301 -> **1.165 (-49.4%)** | 401.9 -> 401.9 |
| `enum_heavy_50` | 5.689 | **2.946** | **-48.2%** | 5.719 | **3.059** | **-46.5%** | 2.983 -> **0.076 (-97.5%)** | 2.609 -> **0.043 (-98.4%)** | 0.078 -> 0.070 | 220.0 -> 220.0 |
| `ex_aug_assign` | 2.531 | 2.521 | -0.4% (noise) | 3.892 | **3.471** | **-10.8%** | 1.229 -> **0.613 (-50.1%)** | 0.505 -> **0.070 (-86.1%)** | 0.624 -> 0.561 | 88.4 -> 88.4 |
| `ex_unit_operations` | 2.877 | **2.193** | **-23.8%** | 4.201 | **3.246** | **-22.7%** | 1.717 -> **0.798 (-53.5%)** | 0.481 -> **0.091 (-81.1%)** | 0.864 -> **0.639 (-26.0%)** | 89.3 -> 89.3 |
| `ex_functions` | 0.883 | 0.884 | +0.1% (noise) | 0.978 | 1.063 | +8.7% (noise) | 0.374 -> **0.274 (-26.7%)** | 0.107 -> **0.018 (-83.2%)** | 0.261 -> 0.241 | 38.6 -> 38.6 |
| `ex_arithmetic` | 0.714 | 0.681 | -4.6% (noise) | 1.051 | 1.105 | +5.1% (noise) | 0.344 -> **0.188 (-45.3%)** | 0.142 -> **0.030 (-78.9%)** | 0.205 -> 0.162 | 38.5 -> 38.5 |
| `small_arith` | 0.520 | 0.476 | -8.5% (noise) | 0.618 | 0.658 | +6.5% (noise) | 0.218 -> **0.107 (-50.9%)** | 0.121 -> **0.041 (-66.1%)** | 0.123 -> 0.088 | 27.7 -> 27.7 |
| `small_branch` | 0.477 | 0.630 | noise (<0.2 ms) | 0.624 | 0.656 | noise (<0.1 ms) | 0.210 -> **0.125 (-40.5%)** | 0.090 -> **0.022 (-75.6%)** | 0.123 -> 0.149 | 27.9 -> 27.9 |

*(Sub-millisecond `Tot` differences on tiny programs `< 1 ms` are within Python process/timer noise; `CmpIR` and `Fold` reductions are consistent across all workloads.)*

### 4.2 `cProfile` (`30x`) & `get_loc` Call Counts

| Workload | `cProfile` Total (s) | Total Function Calls | `get_loc` Calls (1x) | `get_loc` Unique Ratio | `get_loc` `30x` Cumtime (s) | `ast.NodeTransformer.generic_visit` Calls |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| `large_branchy` | 3.961 -> **2.324 (-41.3%)** | 3,040,531 -> **1,732,141 (-43.0%)** | 1,440 -> **540 (-62.5%)** | 1.20x -> **1.00x** | 0.401 -> **0.098 (-75.6%)** | 82,920 -> **0** |
| `temp_heavy_30` | 1.181 -> **0.595 (-49.6%)** | 868,891 -> **469,921 (-45.9%)** | 486 -> **242 (-50.2%)** | 1.00x -> **1.00x** | 0.146 -> **0.040 (-72.6%)** | 26,490 -> **0** |
| `func_heavy_10fn` | 1.022 -> **0.565 (-44.7%)** | 738,901 -> **472,051 (-36.1%)** | 284 -> **154 (-45.8%)** | 1.04x -> **1.01x** | 0.088 -> **0.030 (-65.9%)** | 17,640 -> **0** |

---

## 5. Semantic & Diagnostic Verification

- **Golden MLOG Parity**: Verified byte-for-byte identical MLOG across all 23 compilable `examples/compiler/*.py` files.
- **Boundary & Diagnostic Parity (`tests/test_milestone_f_frontend_perf.py`)**: `7/7` tests passed, verifying `SourceLocation` slots, missing-location fallback, nested IR & `CompileError` coordinates (including lazy error location on constant overflow and reserved `__tmp` names, plus modulo-by-zero), IEEE-754 safe bounds (`MAX_SAFE_INT`, `MIN_SAFE_INT`, `-2**63`), string truthiness deferral (`""`), `BoolOp` short-circuiting, `Subscript` target folding, and direct `ConstantFolder().visit()` compatibility.
- **Full Suite Verification**: `python3 run_tests.py --jvm` (`689/689` passed) and `python3 run_tests.py --all` (`2030/2030` passed, `0` skipped, `0` failures, `0` errors).
- **Default `optimize=False` preserved**.

---

## 6. Remaining Frontend Profile & Recommendation for Milestone G

After Milestone F2, `cProfile` (`30x large_branchy`) shows remaining time is split across:
- Python's C `ast.parse` / `builtins.compile` (`~10.9 ms`),
- `ASTValidator` (`ast.NodeVisitor.visit` + `ast.NodeVisitor.generic_visit` + `ast.iter_fields`, `~8.7 ms`),
- `Compiler` lowering (`compile_expr`, `compile_call`, `compile_if`, `~10.5 ms`).

For **Milestone G**, if further host compilation speedup is desired on large programs, replacing `ast.NodeVisitor.generic_visit` in `ASTValidator` (`mlog/parser.py`) with direct type-dispatched child traversal (mirroring F2's `ConstantFolder` approach) would eliminate the remaining `ast.iter_fields` / `getattr` reflection overhead (`~0.855s` cumtime in `30x large_branchy`).
