# Task handoff

- **Updated**: 2026-12-21
- **Agent**: Antigravity / Gemini 4 Hydrogen
- **Status**: done
- **Goal**: Complete Milestone F: safe nested `continue` reconstruction and `__retval_<fn>` return-expression folding (`F1`), and profile/optimize `SourceLocation` and `ConstantFolder` overhead (`F2`), while keeping all uncommitted Milestone D and E changes intact.

## Done

- **Preserved Milestones D & E (uncommitted on `main` over `d3111f1`)**:
  - Kept all Milestone D/E code, tests, docs, and pre-existing untracked `docs/COMPILER_PERFORMANCE_AUDIT.md`.
- **F1 — Nested `continue` Reconstruction & Return-Expression Simplification (`mlog/decompiler/`, `src/decompiler/`)**:
  - Preserved `WhileNode` (rejected `ForNode` because MLOG `for` allows loop-var reassignment, mutable `stop`, and post-loop reads of `i`).
  - Added `_LoopLatchPlan`, `_build_loop_latch_plan()`, `_emit_continue_with_plan()`, `_allow_epilogue_continue` address-preservation guard (re-structuring without epilogue duplication when any `UnstructuredNode` remains in the region), multi-level outer-epilogue `UnstructuredNode` checks, and `Pattern C` loop-target deferred-else fallback in `CFGStructurer` (`mlog/decompiler/structurer.py`, `src/decompiler/structurer.py`).
  - Updated `FunctionAnalyzer._analyze_candidate_parameters_and_returns()` to use `get_instruction_dest_var()` and added `_fold_retval_returns()` to fold adjacent `__retval_<fn> = expr; return` (`AssignNode`/`CallNode`) into `return expr` (`mlog/decompiler/function_analyzer.py`, `src/decompiler/function_analyzer.py`).
  - Added 11 unit tests (`tests/test_milestone_f_decompiler.py`) and 4 Mindustry `v160.7` JVM differential tests (`tests/test_milestone_f_jvm.py`, registered in `run_tests.py`).
- **F2 — `SourceLocation` & `ConstantFolder` Performance (`mlog/errors.py`, `mlog/parser.py`, `mlog/compiler.py` & `src/` mirrors)**:
  - Added `slots=True` to `SourceLocation`; added direct attribute fast-path with `getattr` fallback in `get_loc()`.
  - Removed eager/unused/duplicate `self.loc()` calls in `Compiler.compile_expr()`, `format_intrinsic_arg()`, `compile_condition()`, and added lazy `error_node` location creation to `format_constant()` (`-45.8% to -62.5%` `get_loc` calls, `1.00x–1.01x` unique ratio).
  - Replaced `ast.NodeTransformer.generic_visit` in `ConstantFolder` with direct `type(node)` dispatch (`_fold_stmts`, `_fold_stmt`, `_fold_expr`), `_make_const_node()`, and fast `_extract_const_val()`, reducing `ConstantFolder` median time by `79.3%–98.4%` and total `optimize=False` compile time on `large_branchy`/`temp_heavy_30`/`func_heavy_10fn`/`enum_heavy_50` by `29.0%–48.2%` with byte-identical MLOG output.
  - Added 7 unit tests in `tests/test_milestone_f_frontend_perf.py`.
- **Docs**: Created `docs/MILESTONE_F_CONTROL_FLOW.md` and `docs/MILESTONE_F_COMPILER_PERFORMANCE.md`; updated `docs/HANDOFF.md`.

## Next

1. Review and optionally commit Milestones D, E, and F changes cleanly (keeping pre-existing untracked `docs/COMPILER_PERFORMANCE_AUDIT.md` separate).
2. For **Milestone G**: Evaluate direct type-dispatched AST traversal in `ASTValidator` (`mlog/parser.py`), multi-latch dynamic-step `range()` structuring if needed, and `dsl_symbols.py` user-function `main` import filtering.

## Blocked

- none

## Verification

- Mirror sync (`diff -rq mlog src`) -> **Pass** (only package shims/stubs/`__pycache__` differ; all modules byte-for-byte identical)
- `python3 tools/build_harness.py --test` -> **Pass** (`Sanity test passed! Assembled 3 instructions cleanly.`)
- `python3 tests/test_agent_memory.py` -> **Pass** (`6/6`)
- `python3 run_tests.py --jvm` -> **`Ran: 689 | Passed: 689 | Skipped: 0 | Failures: 0 | Errors: 0`** (`236.21s`)
- `python3 run_tests.py --all` -> **`Ran: 2030 | Passed: 2030 | Skipped: 0 | Failures: 0 | Errors: 0`** (`430.96s`)
