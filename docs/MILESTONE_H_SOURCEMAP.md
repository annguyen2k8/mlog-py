# Milestone H — SourceMap & DSL Import Correctness

- **Date**: 2026-12-22
- **Baseline**: `main` at `0a7e914` + uncommitted Milestone G working tree
- **Modules Modified**:
  - `mlog/decompiler/sourcemap.py` / `src/decompiler/sourcemap.py` (synchronized byte-for-byte)
  - `run_tests.py` (registered `test_milestone_h_jvm` in `JVM_TEST_MODULES`)
- **Test Suites Added**:
  - `tests/test_milestone_h_sourcemap.py` (10 pure-Python regression & SourceMap audit tests)
  - `tests/test_milestone_h_jvm.py` (2 Mindustry `v160.7` JVM differential tests)

---

## 1. Root Cause

In `SourceMapEmitter.emit_program()` (`mlog/decompiler/sourcemap.py`), DSL import collection was gated asymmetrically on `effective_content_aware`:

```python
effective_content_aware = self.content_aware and not is_content_shadowed(program)
symbols = get_required_dsl_imports(program)
if effective_content_aware:
    rendered_preview = program.to_python(debug=False, content_aware=True)
    symbols.update(extract_dsl_symbols_from_ast(rendered_preview))
```

By contrast, `FunctionProgram.to_python(debug=False)` (`mlog/decompiler/function_ir.py`) and `StructuredProgram.to_python(debug=False)` (`mlog/decompiler/structured_ir.py`) unconditionally render the body first and pass `rendered_body=body` to `get_required_dsl_imports(self, rendered_body=body)`.

Because `SourceMapEmitter.emit_program()` omitted `rendered_preview` whenever `effective_content_aware` was `False`—which affected **both** `decompile_with_source_map(..., content_aware=False)`, `decompile(..., debug=True, content_aware=False)`, and `content_aware=True` when `content` was shadowed by a user variable or function—any DSL symbol introduced during rendering rather than stored as a direct IR call node name was missed:

1. **`raw(...)` calls** emitted by:
   - `InstructionNode` (`instruction_to_python` / `format_semantic_argument` / `format_control_operand` for `control config ... "@copper"`, `control color ... %ff00ff`, `control ... 00`, `set(raw("@counter"), 0)`, Python keyword operands).
   - `UnstructuredNode` (`jump(...)` or raw instructions referencing `@` tokens, keywords, or noncanonical zero spellings).
   - `AssignNode`, `ExprStmtNode`, `CallNode`, `ReturnNode`, `IfNode`, and `WhileNode` conditions/operands containing `ConstantExpr("@...")`.
   - Any of the above inside `FunctionDef`.
2. **`Items` / `Liquids` / `Units` enum references** emitted by `printchar @...` / `format @...` inside `InstructionNode` or `UnstructuredNode` when `content_aware=False`.

---

## 2. Fix & Design Rationale

Updated `SourceMapEmitter.emit_program()` (`mlog/decompiler/sourcemap.py:502-520` and `src/decompiler/sourcemap.py:502-520`) to unconditionally generate `rendered_preview` using `effective_content_aware` and pass it into `get_required_dsl_imports()`:

```python
effective_content_aware = self.content_aware and not is_content_shadowed(program)
rendered_preview = program.to_python(
    debug=False,
    content_aware=effective_content_aware,
)
symbols = get_required_dsl_imports(program, rendered_body=rendered_preview)
```

### Why this is the smallest safe fix

- **Single source of truth for import detection**: Aligns `SourceMapEmitter.emit_program()` (`decompile_with_source_map`, `decompile(..., return_source_map=True)`, and `decompile(..., debug=True)`) directly with `FunctionProgram.to_python()` and `StructuredProgram.to_python()`.
- **No duplicate or unused imports**: `get_required_dsl_imports()` deduplicates via `Set[str]`, `format_import_header()` emits sorted deterministic names, and `rendered_preview` only exposes symbols actually present in the rendered Python AST.
- **Preserves shadowing and `DSL_SYMBOLS` vs `MLOG_EXPORTS` separation**: `collect_used_dsl_symbols()` and `extract_dsl_symbols_from_ast()` both filter against `DSL_SYMBOLS` and exclude user-defined functions (`defined_funcs`) and shadowed variables/parameters (`defined_vars`, AST `defined_names`).
- **No public API or SourceMap schema changes**: `decompile`, `decompile_with_source_map`, `SourceMap`, `SourceMapping`, and `SourceMapEmitter` signatures and JSON formats remain unchanged.
- **Safe under `debug=True`**: `rendered_preview` always passes `debug=False` so preview generation never recurses into `SourceMapEmitter` and `# mlog[...]` debug comments never interfere with AST symbol extraction.

---

## 3. Regression Cases (`tests/test_milestone_h_sourcemap.py`)

Added 10 focused test methods covering:

1. Raw instructions in `InstructionNode` (`control config sorter1 "@copper" ...`, `control color ... %ff00ff ...`, `control enabled ... 1 00 ...`, `set @counter 0`) with `content_aware=False/True` and `debug=False/True`.
2. `printchar @copper` in `InstructionNode` importing `Items` (`content_aware=False`) or `content` (`content_aware=True`).
3. Raw instruction in `UnstructuredNode` preserving fallback comments, `jump(...)`, exact per-instruction addresses, and `from mlog import control, jump, raw`.
4. Raw instructions nested inside `IfNode` and `WhileNode`.
5. Raw instruction inside `FunctionDef`, verifying `FunctionDef` (`is_coarse=True`), `Preamble` (`is_coarse=True`), `ReturnNode`, and `CallNode` mappings.
6. Multiple raw instructions producing a single deduplicated, alphabetically sorted `raw` import and deterministic `SourceMap.to_json()`.
7. `content` variable shadowing with `raw` under both `content_aware=False` and `content_aware=True`.
8. User-defined symbol shadowing (`def main`, `def compile_py`, `def beta`, `def content`, `def null`, `def raw`, `set raw 5`) and `DSL_SYMBOLS` vs `MLOG_EXPORTS` separation.
9. Programs with no raw instructions emitting zero `raw` imports (and no import header at all for pure Python arithmetic).
10. Multi-instruction expression folding and `debug=True` line alignment after inserted imports.

---

## 4. SourceMap Audit & Guarantees

Audited adjacent `SourceMap` / `SourceMapEmitter` behavior across all five checklist areas:

- **Address-to-source mapping after inserted imports**: When `header` is non-empty, `emit_program()` emits `header` (line 1) and `""` (line 2) before `_emit_program_body()`, so all statement and header `python_line` values shift accurately to line 3+ (and advance cleanly past `# mlog[...]` comments when `debug=True`).
- **Multiple instructions per statement**: Folded expressions (`AssignNode`, `ReturnNode`, `CallNode`, etc.) retain sorted deduplicated `source_addresses`; `python_to_mlog()` returns all folded addresses and `mlog_to_python()` maps every folded address back to the statement line.
- **Unstructured instruction preservation**: `UnstructuredNode` emits each instruction individually with `explicit_addrs=[instr.address]`; fallback behavior is unchanged.
- **Nested control flow**: `IfNode` (`If` / `Elif`) and `WhileNode` record header mappings and recurse into indented bodies; `BreakNode` and `ContinueNode` preserve jump addresses.
- **Function boundaries & returns**: `FunctionDef` and `Preamble` (addr 0 jump) are marked `is_coarse=True`, while `ReturnNode` and body statements are non-coarse; `mlog_to_python()` prioritizes non-coarse statement mappings over coarse container ranges.

---

## 5. JVM & Full-Suite Verification

- **Baseline (Milestone G uncommitted tree)**:
  - `python3 tools/build_harness.py --test` -> Pass (`Sanity test passed! Assembled 3 instructions cleanly.`)
  - `python3 tests/test_agent_memory.py -v` -> Pass (`6 / 6`)
  - `python3 run_tests.py --fast` -> Pass (`1353 / 1353`, `135.21s`)
  - `python3 run_tests.py --jvm` -> Pass (`691 / 691`, Milestone G baseline)
  - `python3 run_tests.py --all` -> Pass (`2044 / 2044`, Milestone G baseline)
- **Milestone H JVM Differential Tests (`tests/test_milestone_h_jvm.py`)**:
  - Verified Mindustry `v160.7` runtime parity (`vars`, `text_buffer`, `halted`) for `decompile_with_source_map` -> `compile_py` round-trips across `FunctionDef`, `WhileNode`, `printchar @copper`, `UnstructuredNode` with `@copper`/`@lead`, and shadowed `content` under both `content_aware=False` and `content_aware=True`.
- **Final Verification (Milestone G + Milestone H)**:
  - `python3 -m unittest tests/test_milestone_h_sourcemap.py tests/test_milestone_h_jvm.py -v` -> **12 / 12 Pass**
  - `python3 run_tests.py --fast` -> **1363 / 1363 Pass** (included in `--all`)
  - `python3 run_tests.py --jvm` -> **693 / 693 Pass** (`0` skipped, `0` failures, `0` errors, `222.29s`)
  - `python3 run_tests.py --all` -> **2056 / 2056 Pass** (`0` skipped, `0` failures, `0` errors, `456.71s`)
  - `mlog/` ↔ `src/` byte-for-byte mirror check -> **50 / 50 mirrored files Pass**

---

## 6. Remaining Limitations

- `_DSLSymbolASTVisitor` tracks `defined_names` in a single file-wide set rather than per-function lexical scopes: if a program defines a local parameter or variable with the same name as a DSL symbol (e.g. `def foo(raw): ...`) while another top-level statement uses `raw(...)`, `extract_dsl_symbols_from_ast()` treats `raw` as defined and omits `from mlog import raw` (shared across both `decompile()` and `decompile_with_source_map()`, though `compile_py` itself compiles `raw(...)` as a compiler intrinsic).
- `SourceMapEmitter.emit_program()` calls `program.to_python(debug=False, ...)` to build `rendered_preview` before `_emit_program_body()`, so programs emitted through `SourceMapEmitter` render IR nodes twice (once for import discovery, once for line-by-line mapping).
- Milestone G and Milestone H changes remain uncommitted in the working tree per repository policy.

---

## 7. Recommended Next Milestone

- Review and commit the combined Milestone G + H working tree on `main` (keeping `docs/COMPILER_PERFORMANCE_AUDIT.md` separate unless intended for commit).
- Next engineering focus: **Compiler lowering optimization (`Compiler.compile_expr` / `compile_call`)** or **per-scope AST symbol shadowing in `_DSLSymbolASTVisitor`** (so function-local parameters do not suppress module-level DSL imports).
