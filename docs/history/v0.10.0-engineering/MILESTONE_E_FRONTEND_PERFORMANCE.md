# Milestone E2 — Frontend Validation Performance (Proposal 6 Evaluation & Implementation)

- **Date**: 2026-12-21
- **Baseline**: `main` (`d3111f1` + Milestone D working-tree changes preserved)
- **Environment**: Linux `aarch64` (Termux), `Python 3.14.10`, `OpenJDK 21.0.13.1`
- **Modules Modified**:
  - `mlog/parser.py` / `src/parser.py` (synchronized byte-for-byte)
  - `mlog/compiler.py` / `src/compiler.py` (synchronized byte-for-byte)
  - `mlog/validator.py` / `src/validator.py` (synchronized byte-for-byte)
  - `mlog/__init__.py` / `src/mlog.py` (synchronized byte-for-byte)
- **Test Suites Added**: `tests/test_milestone_e_frontend_perf.py` (7 unit tests)

---

## 1. Profiling Methodology

We profiled `compile_py(..., optimize=False)` and `compile_py(..., optimize=True)` across 8 workloads (`large_branchy` [2,083 AST nodes / 409 instrs], `temp_heavy_30` [921 AST nodes / 245 instrs], `func_heavy_10fn` [580 AST nodes / 193 instrs, 10 functions + `IntEnum`], `raw_heavy_120` [608 AST nodes], `enum_heavy_50` [645 AST nodes, 50 `IntEnum` members], plus `examples/compiler/{aug_assign,unit_operations,functions}.py`).

- **Protocol**: 5 warmup iterations followed by 25 timed iterations per workload (`time.perf_counter()`, median ms), plus `cProfile` (`30x` on `large_branchy`, `temp_heavy_30`, `func_heavy_10fn`) and `tracemalloc` peak heap measurement.
- **Per-Stage Breakdown**: `ast.parse`, `ASTValidator` (`ast_validate`), `Compiler.compile` (`compile_ir`), `Emitter.emit` (`emit`), and `MlogValidator.validate` / `MlogValidator.validate_ir`.

---

## 2. Proposal 6 Evaluation (`docs/COMPILER_PERFORMANCE_AUDIT.md`)

Each sub-item of Proposal 6 was independently evaluated against `cProfile` and validation invariants:

1. **`ASTValidator` `frozenset` Whitelist & Leaf Short-Circuit (`VERIFIED BENEFICIAL`)**:
   - **Finding**: Baseline `cProfile` on `30x large_branchy` confirmed `ASTValidator.generic_visit` took `1.219s` cumtime (`31.7%` of total), allocating a 43/47-element `allowed_nodes` tuple per AST node and performing `671,520` `isinstance` calls (`0.486s` tottime). Additionally, `ASTValidator.visit_Return` was accidentally defined twice (`L298` and `L982`), `visit_Attribute` rebuilt method sets and re-imported `mlog_registry` per node, and `super().generic_visit(node)` ran `ast.iter_fields` on 33 leaf node classes (`Load`, `Store`, `Add`, `Sub`, ...) that have zero AST child nodes.
   - **Action**: Hoisted `_ALLOWED_NODE_TYPES`, `_ALLOWED_NODE_TYPES_WITH_FUNCS`, `_LEAF_NODE_TYPES`, `_ALLOWED_AUGASSIGN_OPS`, and all namespace method `frozenset`s to module level; replaced `isinstance(node, tuple)` with `type(node) in allowed_types` (safe because every allowed `ast` class is concrete); merged the duplicate `visit_Return`; skipped `super().generic_visit(node)` for `_LEAF_NODE_TYPES`.

2. **Deduplicating Module-Level Scans (`VERIFIED BENEFICIAL`)**:
   - **Finding**: `parse_and_validate()` scanned `tree.body` for `Import`/`ImportFrom`/`ClassDef` and called `extract_int_enums()`, and `Compiler.compile()` immediately repeated both `extract_int_enums()` and the identical 50-line import-alias scan.
   - **Action**: Extracted shared `scan_module_imports()` and `ValidatedModuleMetadata` in `mlog/parser.py`, attached `_validated_module_meta` to `tree` in `parse_and_validate()`, and reused defensive copies in `Compiler.compile(tree)` while preserving the fallback scan when `Compiler.compile()` is called directly on an unvalidated `ast.parse()` tree.

3. **Direct IR Validation via `MlogValidator.validate_ir` (`VERIFIED BENEFICIAL WITH STRICT FALLBACK`)**:
   - **Finding**: `MlogValidator.validate()` took `8.9%–12.7%` of baseline compile time (`5.727 ms` on `large_branchy`, `3.691 ms` on `temp_heavy_30`), dominated by `tokenize_mlog_line()` (`4.783 ms` / `3.091 ms`) re-parsing every character of simple identifiers and integers.
   - **Safety Analysis**: Unconditionally trusting IR nodes is unsafe because `raw()` or IR mutations could inject spaces, quotes, `#`, `;`, `\n`, unclosed string literals, negative jump addresses, invalid `select`/`jump` conditions, or exceed `MAX_INSTRUCTIONS` (`1000`) / `MAX_JUMPS` (`500`) / `MAX_LINE_TOKENS` (`16`).
   - **Action**: Implemented `MlogValidator.validate_ir(ir, label_table)` to validate `IRSet`, `IROp`, `IRJump`, and `IRRaw` directly when every token is non-empty and free of `[\s"#;]` (`_UNSAFE_TOKEN_SEARCH`), enforcing all limits, opcode arg counts, non-negative jump targets, and `VALID_CONDITION_OPS`. Any token containing whitespace, quotes, `#`, `;`, newlines, or empty strings falls back to `tokenize_mlog_line()` / `MlogValidator.validate()` so diagnostics remain byte-for-byte identical. `MlogValidator.validate(mlog_text)` remains unchanged for external callers.

---

## 3. Before / After Profiling & Benchmark Results

### 3.1 End-to-End Compile Time & Peak Heap (`25-run median`, `5` warmups)

| Workload | AST Nodes (Visited) | `optimize=False` Before (ms) | `optimize=False` After (ms) | Delta (`False`) | `optimize=True` Before (ms) | `optimize=True` After (ms) | Delta (`True`) | Peak Heap (KiB) |
| :--- | :---: | ---: | ---: | :---: | ---: | ---: | :---: | ---: |
| `large_branchy` | 2083 (1737) | 64.270 | **34.686** | **-46.0%** | 91.680 | **47.372** | **-48.3%** | 969.9 -> 969.9 |
| `temp_heavy_30` | 921 (821) | 28.989 | **14.089** | **-51.4%** | 39.522 | **22.050** | **-44.2%** | 385.3 -> 385.3 |
| `func_heavy_10fn` | 580 (378) | 20.462 | **11.686** | **-42.9%** | 27.666 | **18.879** | **-31.8%** | 302.9 -> 303.5 |
| `raw_heavy_120` | 608 (364) | 14.095 | **10.561** | **-25.1%** | 14.187 | **10.692** | **-24.6%** | 404.3 -> 404.3 |
| `enum_heavy_50` | 645 (125) | 10.711 | **7.555** | **-29.5%** | 11.320 | **8.181** | **-27.7%** | 285.6 -> 285.6 |
| `ex_aug_assign` | 167 (77) | 4.417 | **2.883** | **-34.7%** | 6.019 | **4.228** | **-29.8%** | 88.5 -> 88.6 |
| `ex_unit_operations` | 157 (85) | 4.550 | **3.231** | **-29.0%** | 5.565 | **4.023** | **-27.7%** | 89.3 -> 89.3 |
| `ex_functions` | 31 (25) | 1.537 | **1.024** | **-33.4%** | 1.715 | **1.199** | **-30.1%** | 38.6 -> 38.6 |

### 3.2 Per-Stage Breakdown (Before -> After, median ms)

| Workload | `ast.parse` | `ASTValidator` | `Compiler.compile` | `Emitter.emit` | `MlogValidator` (`validate` -> `validate_ir`) |
| :--- | :---: | :---: | :---: | :---: | :---: |
| `large_branchy` | 10.844 -> 8.218 | 20.830 -> **6.101 (-70.7%)** | 25.662 -> **17.597 (-31.4%)** | 1.357 -> 1.146 | 5.727 -> **1.094 (-80.9%)** |
| `temp_heavy_30` | 3.750 -> 2.823 | 9.205 -> **2.821 (-69.4%)** | 10.132 -> **7.280 (-28.1%)** | 0.640 -> 0.535 | 3.691 -> **0.591 (-84.0%)** |
| `func_heavy_10fn` | 2.702 -> 2.132 | 5.162 -> **1.830 (-64.5%)** | 9.561 -> **7.097 (-25.8%)** | 0.590 -> 0.507 | 2.273 -> **0.430 (-81.1%)** |
| `enum_heavy_50` | 2.569 -> 2.078 | 2.122 -> **1.317 (-37.9%)** | 5.199 -> **3.748 (-27.9%)** | 0.171 -> 0.151 | 0.653 -> **0.154 (-76.4%)** |

`cProfile` (`30x large_branchy`): total time `3.842s -> 2.640s` (`-31.3%`), `ASTValidator.generic_visit` cumtime `1.219s -> 0.632s` (`-48.2%`), `MlogValidator.validate` (`0.330s`) -> `validate_ir` (`0.100s`, `-69.7%`).

---

## 4. Preserved Validation Invariants & Verification

- **Byte-for-Byte MLOG Parity**: Verified across all 23 compilable `examples/compiler/*.py` files for both `optimize=False` and `optimize=True`, with `validate=True` and `validate=False`.
- **Diagnostic Parity**: `tests/test_milestone_e_frontend_perf.py` verifies identical `CompileError` source locations/messages and identical `ValidationError` exceptions across `MlogValidator.validate()` and `MlogValidator.validate_ir()` (including `raw()` with spaces, unterminated strings, embedded newlines, negative/non-int jump targets, invalid `jump`/`select` conditions, >16 tokens, >500 jumps, and >1000 instructions).
- **Remaining Frontend Hotspots**: `SourceLocation` allocation (`get_loc`) and `ConstantFolder` (`ast.NodeTransformer`) remain the largest remaining pure-Python overhead inside `Compiler.compile` (~`17.6 ms` on `large_branchy`), and are good candidates for a future Milestone F if further host speedup is needed.
