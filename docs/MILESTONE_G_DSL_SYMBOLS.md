# Milestone G2 & G3 — DSL Symbol Export Correctness and Multi-Latch Loop Investigation

- **Date**: 2026-12-21
- **Baseline**: `main` at `0a7e914` (`feat(decompiler): complete control-flow and frontend optimization milestones`)
- **Modules Modified (G2)**:
  - `mlog/metadata.py` / `src/metadata.py` (synchronized byte-for-byte)
  - `mlog/decompiler/dsl_symbols.py` / `src/decompiler/dsl_symbols.py` (synchronized byte-for-byte)
- **Test Suites Added**:
  - `tests/test_milestone_g_dsl_symbols.py` (7 test methods covering G2 + G3)
  - `tests/test_milestone_g_jvm.py` (2 Mindustry `v160.7` JVM differential tests, registered in `run_tests.py`)

---

## 1. G2 — DSL Symbol Export Correctness

### 1.1 Root Causes
When a user-defined function or variable was named `main` (or another host/API export such as `compile_py`, `decompile`, `AnalysisCache`, or a DSL symbol like `beta`, `content`, `null`, `raw`, `Align`), the decompiler could emit an invalid import such as `from mlog import main`:

1. **`MLOG_EXPORTS` conflated package `__all__` API exports with decompiler DSL symbols**:
   - `mlog/metadata.py` defines `MLOG_EXPORTS` as the full public `__all__` list of the `mlog` package, which includes host/CLI/analyzer symbols (`main`, `compile_py`, `CompileResult`, `decompile`, `decompile_with_source_map`, `AnalysisCache`, `CacheStats`, `_OpCallable`, `__version__`, etc.).
   - `mlog/decompiler/dsl_symbols.py` checked `MLOG_EXPORTS` in `CallNode`, `CallExpr`, `UnknownExpr`, `InstructionNode`, `UnstructuredNode`, and `extract_dsl_symbols_from_ast()`.
   - Consequently, calling a user-defined function `main(...)` (via `CallNode`/`CallExpr` in `collect_used_dsl_symbols`) or referencing an uninitialized MLOG variable `main` (via `extract_dsl_symbols_from_ast`) matched `"main" in MLOG_EXPORTS` and emitted `from mlog import main`.
   - Even when `extract_dsl_symbols_from_ast(rendered_body)` excluded `def main(...):` via `defined_names`, `get_required_dsl_imports()` merged `symbols.update(ast_symbols)` onto the already-polluted result of `collect_used_dsl_symbols(program)`.
2. **User-defined function and variable shadowing in `collect_used_dsl_symbols()`**:
   - `collect_used_dsl_symbols()` did not exclude user-defined `program.functions` names (`main`, `beta`, `content`, `null`, etc.) when visiting `CallNode` / `CallExpr`.
   - `VariableExpr` matched bare `name in ALL_REGISTRY_ENUMS` (such as a user variable named `Align`) and bare `name == "raw"` (such as a user variable named `raw`) even though enum accesses use dotted `EnumName.member` paths and `raw(...)` uses `CallExpr` / `CallNode`.

### 1.2 Implemented Fix
1. **SSOT separation in `mlog/metadata.py` (`src/metadata.py`)**:
   - Added `DSL_SYMBOLS: Set[str]` containing strictly the valid Mindustry Logic DSL imports (`ALLOWED_INTRINSICS | set(ALL_REGISTRY_ENUMS.keys()) | BUILTIN_VARIABLES | {"Array", "beta", "content", "cutscene", "marker", "music", "null", "raw", "sound", "Vars"}`).
   - Kept `MLOG_EXPORTS` completely unchanged so all existing package exports and `.pyi` stubs remain intact.
2. **Shadow-aware collection in `mlog/decompiler/dsl_symbols.py` (`src/decompiler/dsl_symbols.py`)**:
   - Switched `dsl_symbols.py` from `MLOG_EXPORTS` to `DSL_SYMBOLS`.
   - Collected user-defined function names (`defined_funcs`) and user-defined variable/parameter names (`defined_vars`) in `collect_used_dsl_symbols(program)`.
   - Excluded `defined_funcs` from `CallExpr`, `CallNode`, `UnknownExpr`, `VariableExpr`, and the final returned symbol set.
   - Restricted `VariableExpr` matching to dotted `root.member` expressions (where `root in DSL_SYMBOLS` and unshadowed) and unshadowed `"null"`, preventing bare user variables named `raw` or `Align` from emitting unused imports.
   - Extracted shared `_collect_instruction_symbols()` for `InstructionNode` and `UnstructuredNode`, and added `visit_ClassDef` to `_DSLSymbolASTVisitor`.

### 1.3 Verification
- Tested `def main(x)`, `def compile_py(x)`, `def decompile(x)`, `def beta(x)`, `def content(x)`, `def null(x)` round-trips (with and without real intrinsics, `content_aware=False`/`True`, and `decompile_with_source_map`).
- Tested uninitialized (`main`, `compile_py`, `decompile`, `AnalysisCache`) and shadowed (`raw`, `Align`, `null`) variables.
- Verified end-to-end Mindustry `v160.7` JVM differential round-trip parity in `tests/test_milestone_g_jvm.py`.

---

## 2. G3 — Multi-Latch Dynamic-Step Loop Investigation

### 2.1 How Dynamic-Step `for` Loops Compile
`Compiler.compile_for()` (`mlog/compiler.py:6650-6697`) lowers `for i in range(start, stop, step):` when `step` is not a compile-time integer literal into:
1. **A 4-instruction multi-exit pre-entry guard** (`A .. A+3`):
   - `A:   jump A+3 lessThanEq step_val 0`
   - `A+1: jump orelse_lbl greaterThanEq i stop_val`
   - `A+2: jump body_lbl always 0 0`
   - `A+3: jump orelse_lbl lessThanEq i stop_val`
2. **Loop body** (`[body_lbl .. L-1]`): any `continue` emits `jump L always 0 0`.
3. **A 5-instruction multi-latch epilogue diamond** (`[L .. L+4]`):
   - `L:   op add i i step_val`
   - `L+1: jump L+4 lessThanEq step_val 0`
   - `L+2: jump body_lbl lessThan i stop_val`
   - `L+3: jump orelse_lbl always 0 0`
   - `L+4: jump body_lbl greaterThan i stop_val`

### 2.2 Why Forced Structuring of Nested `continue` Is Unsafe
Inspection of `CFGStructurer` (`mlog/decompiler/structurer.py`) and empirical round-trip testing confirm that multi-latch epilogue duplication must **not** be forced:

1. **Pre-entry guard already retains `UnstructuredNode` with numeric exit addresses**:
   - In `A .. A+3`, both `A+1` and `A+3` jump conditionally to `orelse_lbl` (`L+5`), skipping `[body_lbl .. L+4]`. `CFGStructurer` emits `UnstructuredNode`s (`jump(orelse_lbl, ...)`).
   - Under Milestone F1's address-preservation contract (`_allow_epilogue_continue = False` whenever any `UnstructuredNode` remains in the region), duplicating epilogue instructions inside the loop body would shift `orelse_lbl` and invalidate the raw `jump(orelse_lbl, ...)` addresses in the pre-entry guard.
2. **Non-linear multi-latch epilogue (`len(loop.latches) == 2`)**:
   - Unlike single-latch `for` loops (whose epilogue `[U, L)` is a straight-line basic block ending in a single back-edge), `[L .. L+4]` contains an internal conditional branch (`L+1`), an internal exit jump (`L+3`), and two distinct back-edges (`L+2`, `L+4`).
   - Duplicating a multi-block control-flow diamond at every nested `continue` site would bloat code, duplicate `SourceMap` instruction provenance across multiple Python AST statements, and still remain unsafe whenever any `UnstructuredNode` (such as the pre-entry guard or an unstructured `break`) exists in the region.
3. **Existing fallback integrity**:
   - Leaving `_build_loop_latch_plan()` restricted to `len(loop.latches) == 1` preserves the zero-guessing `UnstructuredNode` fallback (`jump(L, "always", 0, 0)`) and maintains a complete `SourceMap` across all MLOG addresses (`0..n-1`), verified in `tests/test_milestone_g_dsl_symbols.py::TestG3MultiLatchDynamicStepFallback`.
