# Milestone J — Compiler Lowering Performance & Allocation Reduction

- **Date**: 2026-12-22
- **Repository / Branch**: `mlog-py` / `main` (building on preserved uncommitted Milestones G, H, and I)
- **Target Engine**: Mindustry v8 (`v160.7`)
- **Modules Modified**:
  - `mlog/ir.py` / `src/ir.py` (synchronized byte-for-byte)
  - `mlog/compiler.py` / `src/compiler.py` (synchronized byte-for-byte)
- **Test Suites Added**:
  - `tests/test_milestone_j_lowering.py` (8 pure-Python regression & parity tests)
  - `tests/test_milestone_j_jvm.py` (3 Mindustry `v160.7` JVM differential tests registered in `run_tests.py`)

---

## 1. Objective & Scope

Milestone J profiles and optimizes the Python-to-MLOG compiler lowering pipeline (`Compiler` and `IRNode`) while preserving exact compiler semantics, diagnostics, `SourceLocation` metadata, MLOG output, and the `optimize=False` default.

Out-of-scope correctness/symbol-analysis items tracked separately:
1. User-defined `raw()` collision with compiler intrinsic dispatch.
2. Global-program scope of `is_content_shadowed()`.
3. Replacing `_DSLSymbolASTVisitor.generic_visit()` reflection in `dsl_symbols.py`.

---

## 2. Baseline Methodology (J1)

We profiled the end-to-end compilation pipeline across 13 workloads:
- **Stress workloads**:
  - `large_branchy` (4,070 AST nodes / 948 IR nodes / 813 emitted MLOG instructions; 45 branchy `if/else` blocks with modulo, bitwise, arithmetic, and `write()`)
  - `temp_heavy_30` (1,705 AST nodes / 426 IR nodes / 426 emitted instructions; 30 deep temporary-generating arithmetic/bitwise expressions)
  - `func_heavy_10fn` (556 AST nodes / 183 IR nodes / 152 (`optimize=False`) or 142 (`optimize=True`) emitted instructions; 10 user functions + `IntEnum` + sequential calls)
  - `raw_heavy_120` (1,125 AST nodes / 120 emitted instructions; 120 `raw()` / `set()` / `op()` calls)
  - `enum_heavy_50` (485 AST nodes / 51 emitted instructions; 50 `IntEnum` members + 25 expressions)
- **Small & example workloads**: `small_expr`, `small_func`, and `examples/compiler/{functions,arithmetic,aug_assign,unit_operations,beta_block_array,content_aware_dsl}.py`.

**Measurement protocol**:
- **Host timing**: `5` warmup iterations followed by `30` timed iterations (`time.perf_counter()`, median ms) for `compile_py(..., optimize=False)`, `compile_py(..., optimize=True)`, and individual stages (`ast.parse`, `ASTValidator`, `Compiler.compile` with `fold_constants=True` and `fold_constants=False`, `IROptimizerPipeline.optimize`, `Emitter.emit`, `MlogValidator.validate_ir`).
- **Call & hotspot profiling**: `cProfile` over `30x` `Compiler.compile` for each of the 5 stress workloads.
- **Allocation profiling**: `tracemalloc` peak traced heap for `Compiler.compile` (`CmpKiB`) and full `compile_py` (`FullKiB`).
- **Target-side separation**: Generated MLOG instruction counts and Mindustry `v160.7` `LExecutor` execution (`steps`, `ticks`, `halted`, `vars`, `memory`, `text_buffer`) were snapshotted separately from host compilation speed.

---

## 3. Baseline Profiling Evidence & Bottlenecks (J2)

Prior milestones already optimized `ASTValidator`, `ConstantFolder`, `get_loc()`, and `MlogValidator.validate_ir()`. Baseline `cProfile` on `Compiler.compile` (`30x`) identified five lowering-specific bottlenecks:

1. **Unnecessary per-IR `__dict__` and `__tmpN` string allocations (`mlog/ir.py`, `mlog/compiler.py`)**:
   - `IRNode`, `IRLabel`, `IRSet`, `IROp`, `IRJump`, and `IRRaw` were `@dataclass` classes without `slots=True`, allocating a `__dict__` on every emitted IR instruction (`948` objects in `large_branchy`, `426` in `temp_heavy_30`).
   - `Compiler.new_temp()` formatted `f"__tmp{self._temp_counter}"` on every temporary (`405` in `large_branchy`, `390` in `temp_heavy_30`).
2. **`ast.walk()` reflection in `_collect_function_call_sites()` and `_expr_may_read_var()` (`mlog/compiler.py`)**:
   - On `30x func_heavy_10fn`, `_reject_recursive_functions()` consumed `0.136s / 0.324s` (`42.0%` of `Compiler.compile`), driven by `ast.walk()` (`13,800` calls), `ast.iter_child_nodes()` (`24,000` calls), `ast.iter_fields()` (`35,700` calls), `getattr()` (`23,400` calls), and `deque` operations.
   - `_expr_may_read_var()` similarly called `ast.walk()` on every non-final function argument and every `BoolOp` operand.
3. **Redundant array constructor checks (`mlog/compiler.py`)**:
   - On `30x raw_heavy_120`, `_is_beta_array_constructor`, `_is_legacy_array_constructor`, `_is_local_array_constructor`, and `_is_block_array_constructor` ran `33,600` times (`0.072s`, `17.7%` of `Compiler.compile`) because module pre-allocation, `compile_stmt()`, `compile_assignment()`, and `compile_call()` each called all four predicates separately.
4. **Unused `SourceLocation` allocations, redundant `local_arrays.items()`, and eager string escaping (`mlog/compiler.py`)**:
   - `compile_assignment()` allocated `loc = self.loc(node)` unconditionally even for simple variable assignments (`x = expr`) that never use `loc`.
   - `compile_attribute()` allocated `loc = self.loc(node)` before handling `Vars.*`, `IntEnum`, `ENUM_CLASS_TO_REGISTRY`, `Array.size`, and `ContentDef.mlog_token`.
   - `compile_call()` allocated `loc = self.loc(call)` before delegating to the 14 namespace `compile_*_method()` helpers, which each called `self.loc(call)` a second time.
   - `format_name()` iterated `self.allocator.local_arrays.items()` (`21,690` `.items()` calls in `30x large_branchy`) even when `local_arrays` was empty.
   - `format_constant()` and `format_intrinsic_arg()` ran 5 sequential `.replace()` passes on every string literal even when no escapable characters were present.
5. **`_ir_range_always_terminates()` allocations and recursive `compile_expr()` leaf calls (`mlog/compiler.py`)**:
   - `compile_if(..., has_else=True)` called `_ir_range_always_terminates()` (`1,350` calls / `0.102s` cumtime on `30x large_branchy`), unconditionally slicing `self.instructions[start_idx:end_idx]` and allocating `local_labels`, `visited`, and `worklist` even when the branch body contained zero unconditional terminators.
   - `compile_expr()` incurred `50,040` calls on `30x large_branchy` and `26,280` calls on `30x temp_heavy_30` largely to resolve leaf `ast.Name` and `ast.Constant` operands inside `BinOp` and `Compare`, plus `324,420` `isinstance()` checks across hot lowering paths.

---

## 4. Implemented Optimizations & Rationale (J3)

1. **Slotted IR Dataclasses & Immutable Precomputed Temp Names (`mlog/ir.py`, `mlog/compiler.py`)**:
   - Added `@dataclass(slots=True)` to `IRNode`, `IRLabel`, `IRSet`, `IROp`, `IRJump`, and `IRRaw`.
   - Added immutable module-level `_TMP_NAMES: Tuple[str, ...] = tuple(f"__tmp{i}" for i in range(512))` used by `Compiler.new_temp()` for indices `< 512` (zero cross-compilation mutable state; independent `Compiler` instances still reset `_temp_counter = 0`).
2. **Direct AST Traversal & Unified Array Constructor Dispatch (`mlog/compiler.py`)**:
   - Replaced `ast.walk()` in `_collect_function_call_sites()` and `_expr_may_read_var()` with explicit `type(node)` traversal (with `ast.iter_child_nodes()` fallback for unexpected AST nodes), preserving exact traversal semantics and `format_name()` validation.
   - Consolidated the four `_is_*_array_constructor()` predicates into a single `_array_constructor_kind()` helper using `type(func_node)` and `_BASE_ARRAY_CTOR_NAMES` fast rejection, eliminating duplicate checks across `compile()`, `compile_stmt()`, `compile_assignment()`, and `compile_call()`. Retained the four `_is_*_array_constructor()` methods as thin wrappers for API compatibility.
   - Replaced the 14-branch `if ns == ...` chain in `compile_call()` with a module-level `_NAMESPACE_METHOD_MAP` dict lookup.
3. **Scoped `SourceLocation` Allocation & Fast Name/Constant Formatting (`mlog/compiler.py`)**:
   - Deferred `self.loc()` in `compile_assignment()`, `compile_attribute()`, `compile_call()`, and `compile_while()` until a path that uses `loc` is reached.
   - Guarded `format_name()`'s `local_arrays` loop with `if local_arrays:`.
   - Added `_STR_NEEDS_ESCAPE_SEARCH = re.compile(r'[\r\n\\"]').search` and `type(val)` dispatch in `format_constant()` and `format_intrinsic_arg()` so clean strings and integer/name arguments bypass `.replace()` chains and redundant `_extract_const_val()` calls.
4. **Zero-Allocation Terminator Pre-Scan, `type(...) is ...` Dispatch & Leaf Operand Fast-Paths (`mlog/compiler.py`)**:
   - Added a zero-allocation pre-scan in `_ir_range_always_terminates()`: if `[start_idx, end_idx)` contains no `IRJump(cond="always")`, `IRRaw(opcode in ("stop", "end"))`, or `IRSet(to="@counter")`, every instruction falls through to `idx + 1` so reachability immediately returns `False` without slicing or allocating `local_labels`/`visited`/`worklist`.
   - Converted `BITWISE_BIN_OPS` to a `frozenset`, used `BIN_OP_MAP.get()` / `CMP_OP_MAP.get()`, and switched hot lowering paths (`_is_literal_float`, `_get_literal_int`, `_constant_truthiness`, `compile_stmt`, `compile_expr`, `compile_condition`) from `isinstance()` to exact `type(node) is ...` checks.
   - Added safe leaf operand fast-paths in `compile_expr(ast.BinOp)`, `compile_expr(ast.Compare)`, and `compile_condition(ast.Compare)` for plain `ast.Name` (when no arrays are allocated and not `__tmp*`) and in-range `int` `ast.Constant` nodes, falling back to `self.compile_expr()` for all other cases.

---

## 5. Before / After Measurements (Host-Side Compilation & Allocations)

Protocol: `5` warmups, `30` timed iterations (`time.perf_counter()` median ms), `tracemalloc` peak KiB. All timings below measure **host Python compilation** only.

### 5.1 End-to-End & Stage Breakdown (Before -> After, median ms)

| Workload | `Tot(F)` Before -> After | Delta (`F`) | `Tot(T)` Before -> After | Delta (`T`) | `Cmp(F)` Before -> After | `CmpNoFd` Before -> After | `CmpKiB` Before -> After |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `large_branchy` | 38.793 -> **31.379** | **-19.1%** | 73.524 -> **61.106** | **-16.9%** | 16.891 -> **12.060 (-28.6%)** | 14.276 -> **9.099 (-36.3%)** | 222.3 -> **165.9 (-25.4%)** |
| `temp_heavy_30` | 12.959 -> **11.544** | **-10.9%** | 25.297 -> **22.806** | **-9.8%** | 6.189 -> **4.891 (-21.0%)** | 5.088 -> **3.876 (-23.8%)** | 107.5 -> **72.2 (-32.8%)** |
| `func_heavy_10fn` | 7.097 -> **5.361** | **-24.5%** | 10.110 -> **7.938** | **-21.5%** | 3.420 -> **1.915 (-44.0%)** | 3.152 -> **1.492 (-52.7%)** | 44.7 -> **35.9 (-19.7%)** |
| `raw_heavy_120` | 12.457 -> **8.803** | **-29.3%** | 13.642 -> **9.785** | **-28.3%** | 5.040 -> **2.197 (-56.4%)** | 4.530 -> **1.703 (-62.4%)** | 27.3 -> **22.4 (-17.9%)** |
| `enum_heavy_50` | 3.938 -> **3.320** | **-15.7%** | 5.248 -> **4.372** | **-16.7%** | 0.904 -> **0.554 (-38.7%)** | 0.751 -> **0.432 (-42.5%)** | 16.8 -> **13.6 (-19.0%)** |
| `small_expr` | 0.541 -> **0.449** | **-17.0%** | 0.906 -> **0.786** | **-13.2%** | 0.214 -> **0.137 (-36.0%)** | 0.189 -> **0.111 (-41.3%)** | 6.3 -> **4.4 (-30.2%)** |
| `small_func` | 0.909 -> **0.758** | **-16.6%** | 1.510 -> **1.264** | **-16.3%** | 0.408 -> **0.253 (-38.0%)** | 0.406 -> **0.218 (-46.3%)** | 10.2 -> **8.1 (-20.6%)** |
| `ex_functions` | 0.572 -> **0.398** | **-30.4%** | 0.693 -> **0.478** | **-31.0%** | 0.262 -> **0.128 (-51.1%)** | 0.235 -> **0.112 (-52.3%)** | 7.3 -> **5.7 (-21.9%)** |
| `ex_arithmetic` | 0.477 -> **0.381** | **-20.1%** | 0.780 -> **0.733** | **-6.0%** | 0.187 -> **0.111 (-40.6%)** | 0.157 -> **0.087 (-44.6%)** | 5.6 -> **3.9 (-30.4%)** |
| `ex_aug_assign` | 1.670 -> **1.370** | **-18.0%** | 2.968 -> **2.540** | **-14.4%** | 0.571 -> **0.425 (-25.6%)** | 0.504 -> **0.384 (-23.8%)** | 12.8 -> **10.5 (-18.0%)** |
| `ex_unit_operations` | 1.875 -> **1.528** | **-18.5%** | 2.605 -> **2.318** | **-11.0%** | 0.662 -> **0.408 (-38.4%)** | 0.561 -> **0.298 (-46.9%)** | 7.2 -> **6.0 (-16.7%)** |
| `ex_beta_block_array` | 0.998 -> 1.260 | noise (<0.3 ms) | 1.638 -> 1.824 | noise (<0.2 ms) | 0.262 -> **0.212 (-19.1%)** | 0.222 -> **0.177 (-20.3%)** | 7.0 -> **6.3 (-10.0%)** |
| `ex_content_aware_dsl` | 1.799 -> **1.679** | **-6.7%** | 2.318 -> **2.080** | **-10.3%** | 0.546 -> **0.403 (-26.2%)** | 0.495 -> **0.334 (-32.5%)** | 6.2 -> **5.5 (-11.3%)** |

*(Sub-millisecond `Tot` variance on tiny examples is within process/timer jitter; `Cmp(F)`, `CmpNoFd`, and `CmpKiB` improved consistently across all 13 workloads.)*

### 5.2 `cProfile` Call & Time Reduction (`30x` `Compiler.compile`)

| Workload | Total Calls Before -> After | Delta | Profiled Time (s) Before -> After | Key Call Reductions |
| :--- | :---: | :---: | :---: | :--- |
| `large_branchy` | 875,971 -> **432,391** | **-50.6%** | 1.257 -> **0.815 (-35.2%)** | `compile_expr`: 50,040 -> **17,640**; `get_loc`: 31,230 -> **25,740** |
| `temp_heavy_30` | 252,151 -> **181,051** | **-28.2%** | 0.463 -> **0.325 (-29.8%)** | `compile_expr`: 26,280 -> **12,780**; `get_loc`: 13,860 -> **12,780** |
| `func_heavy_10fn` | 281,251 -> **74,461** | **-73.5%** | 0.324 -> **0.151 (-53.4%)** | `ast.walk` / `iter_child_nodes`: 13,800 / 24,000 -> **0** |
| `raw_heavy_120` | 332,101 -> **94,171** | **-71.6%** | 0.406 -> **0.190 (-53.2%)** | Array ctor checks: 33,600 -> **6,000**; `get_loc`: 9,600 -> **4,800** |
| `enum_heavy_50` | 47,611 -> **26,071** | **-45.2%** | 0.069 -> **0.047 (-31.9%)** | `get_loc`: 2,310 -> **1,530**; `compile_expr`: 3,780 -> **1,530** |

---

## 6. Optimizer Interaction (J4)

- **`optimize=False` (default preserved)**: Lowering optimizations cut `Compiler.compile` time by **19.1%–56.4%** across all workloads and `CmpKiB` by **10.0%–32.8%**, with zero reliance on `IROptimizerPipeline`.
- **`optimize=True`**: End-to-end compilation also sped up by **6.0%–31.0%** across the benchmark suite (`73.524 -> 61.106 ms` on `large_branchy`, `10.110 -> 7.938 ms` on `func_heavy_10fn`, `13.642 -> 9.785 ms` on `raw_heavy_120`). Because `IRNode` classes now use `slots=True`, `IROptimizerPipeline` benefits modestly from reduced object footprint and faster slot attribute lookups (`Opt` on `large_branchy`: `32.062 -> 28.324 ms`), while on `temp_heavy_30` `Opt` (`11.073 -> 11.179 ms`) remains dominated by `SingleUseTempPropagationPass` and `TempRegisterReusePass` liveness analysis.

---

## 7. Semantic & Regression Verification (J5)

- **Bit-for-bit MLOG, Label Table, & `SourceLocation` Parity**: Verified 100% identical `mlog`, `label_table`, and `(type, str, SourceLocation)` across all 13 benchmark workloads and all 23 compilable `examples/compiler/*.py` files for both `optimize=False` and `optimize=True`.
- **Mindustry `v160.7` JVM Differential Parity**: Executed `large_branchy` (`438` steps, `55` ticks), `temp_heavy_30` (`426` steps, `54` ticks), `func_heavy_10fn` (`132` / `122` steps), `enum_heavy_50` (`51` steps), `small_expr` (`12` steps), and `small_func` (`22` / `21` steps) before and after; observed identical `vars`, `memory`, `text_buffer`, `steps`, `ticks`, and `halted` state (emitted program runtime behavior is unchanged).
- **Test Suites**:
  - `python3 tools/build_harness.py --test` -> **Pass** (`Sanity test passed! Assembled 3 instructions cleanly.`)
  - `python3 tests/test_agent_memory.py -v` -> **Pass** (`6/6`)
  - `python3 -m unittest tests/test_milestone_j_lowering.py tests/test_milestone_j_jvm.py -v` -> **Pass** (`11/11`)
  - `mlog/` ↔ `src/` mirror check (`diff -q mlog/ir.py src/ir.py`, `diff -q mlog/compiler.py src/compiler.py`, `diff -q mlog/__init__.py src/mlog.py`) -> **Pass** (`0` diffs)
  - `python3 run_tests.py --fast` -> **Pass** (`1379/1379`, `0` skipped, `0` failures, `0` errors, `112.42s`)
  - `python3 run_tests.py --jvm` -> **Pass** (`699/699`, `0` skipped, `0` failures, `0` errors, `250.37s`)
  - `python3 run_tests.py --all` -> **Pass** (`2078/2078`, `0` skipped, `0` failures, `0` errors, `488.93s`)

---

## 8. Remaining Bottlenecks & Recommended Next Milestone

- **Remaining Host Bottlenecks**:
  1. Python C `ast.parse()` accounts for `44%–54%` of `compile_py(..., optimize=False)` time on large files (`13.85 ms` / `31.38 ms` on `large_branchy`, `4.79 ms` / `8.80 ms` on `raw_heavy_120`) and dominates `FullKiB` heap allocation (`2,013.2 KiB` on `large_branchy`).
  2. When `optimize=True`, `IROptimizerPipeline` (`28.32 ms` on `large_branchy`, `11.18 ms` on `temp_heavy_30`) accounts for `46%–49%` of total compile time due to per-instruction `_get_ir_defs_uses` / liveness computation.
  3. Eager `SourceLocation` construction (`get_loc`) still occurs once per emitted IR node (`25,740` calls in `30x large_branchy`).
- **Recommended Next Milestone**:
  1. Review and commit the accumulated uncommitted Milestone G, H, I, and J changes cleanly on `main` (keeping `docs/COMPILER_PERFORMANCE_AUDIT.md` separate unless intended).
  2. Next engineering focus: resolve the three tracked out-of-scope items (user-defined `raw()` vs compiler intrinsic dispatch, lexical `is_content_shadowed()` scope, and `_DSLSymbolASTVisitor` direct dispatch) or optimize `IROptimizerPipeline` `_get_ir_defs_uses` sharing across `SingleUseTempPropagationPass` and `TempRegisterReusePass`.
