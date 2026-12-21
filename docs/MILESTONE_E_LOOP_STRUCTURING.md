# Milestone E1 — Function Loop Structuring & Shared CFG Architecture

- **Date**: 2026-12-21
- **Baseline**: `main` (`d3111f1` + Milestone D working-tree changes preserved)
- **Target Engine**: Mindustry v8 (`v160.7`, commit `17012d61d`, `archash=7445105cd2`)
- **Modules Modified**:
  - `mlog/decompiler/cfg.py` / `src/decompiler/cfg.py` (synchronized byte-for-byte)
  - `mlog/decompiler/structurer.py` / `src/decompiler/structurer.py` (synchronized byte-for-byte)
  - `mlog/decompiler/function_analyzer.py` / `src/decompiler/function_analyzer.py` (synchronized byte-for-byte)
- **Test Suites Added / Updated**:
  - `tests/test_milestone_e_decompiler.py` (11 unit tests)
  - `tests/test_milestone_e_jvm.py` (4 Mindustry `v160.7` JVM differential test methods, registered in `run_tests.py`)
  - `tests/test_p8_remediation.py` (updated `multi_func_math` expected line count `22 -> 21` and asserted `elif val > high:` recovery)

---

## 1. Reproduced Issues & Root Causes (E1.1)

Prior to Milestone E, `FunctionAnalyzer` (`mlog/decompiler/function_analyzer.py`) maintained a separate, ad-hoc linear scanner (`FunctionAnalyzer._structure_range()`) that bypassed `CFGStructurer` dominance and natural-loop analysis whenever user-defined functions (`def`) were present in a program. This caused two major structuring defects (plus related control-flow bugs):

1. **Guarded Rotated Loops Not Fused (`if i < bound: while True: ... if i >= bound: break`)**:
   - `Compiler._compile_loop()` emits guarded post-test loops (`jump EXIT !C; BODY; jump BODY C`).
   - `CFGStructurer` fuses these via `_match_guarded_rotated_loop()`, whereas `FunctionAnalyzer._structure_range()` had no rotated-loop matcher and decomposed the entry guard into an outer `IfNode` wrapping a bottom-tested `while True: ... if i >= bound: break`.

2. **Leading `if cond: continue` Mistaken for Loop Exit Condition**:
   - In `FunctionAnalyzer._structure_range()`, when a loop header `curr_addr` started with a conditional jump (e.g. `4: jump 6 notEqual i 2` for a leading `if i == 2: continue` inside `for i in range(n):`, or `3: jump 6 greaterThanEq i 2` inside `while True:`), `FunctionAnalyzer` blindly assumed *any* conditional jump at `curr_addr` was the loop's exit condition (`exit_addr = instr.jump_target`, `cond = invert(instr)`), without checking whether `jump_target` actually left the natural loop body.
   - Combined with `if target >= stop_addr: curr_addr += 1; continue` silently dropping unconditional jumps (e.g. `break` jumps targeting outside the misidentified loop range), this produced semantically broken Python such as:

```python
# Before E1 (for_lead_continue inside function)
from mlog import jump

def sum_skip(n):
    s = 0
    i = 0
    if i < n:
        while i == 2:
            jump(7, "always", 0, 0)
            s = s + i
            i = i + 1
    return s
```

```python
# Before E1 (while True with leading if/continue inside function)
def wait_skip(n):
    i = 0
    s = 0
    while i < 2:
        i = i + 1
        continue
        if i >= n:
            pass
        s = s + i
        i = i + 1
    return s
```

---

## 2. Shared Architecture & Implementation (E1.2 / E1.3)

Instead of duplicating dominance, loop detection, guarded-rotation matching, `elif` recovery, and `UnstructuredNode` fallbacks inside `FunctionAnalyzer`, we unified both pipelines around shared CFG/loop primitives while keeping function discovery, calling-convention analysis, and global/function address boundaries intact:

1. **Reusable Region CFG Primitive (`CFGBuilder.build` / `build_region_cfg` in `mlog/decompiler/cfg.py`)**:
   - Parameterized `CFGBuilder.build()` with `entry_address`, `stop_address`, `excluded_ranges`, `call_jump_addresses`, and `terminal_addresses` (preserving full original 0-based `MlogInstruction` indices so `SourceMap` provenance remains exact).
   - Within a function or global region, call jumps (`call_jump_addresses`) behave as linear fallthrough statements in the caller's CFG rather than jumping into callee addresses; function return sites (`terminal_addresses`) terminate control flow locally.
   - Excluded function address ranges (`excluded_ranges`) are skipped when building the global CFG.

2. **Region-Aware `CFGStructurer` (`mlog/decompiler/structurer.py`)**:
   - Extended `CFGStructurer.__init__` with optional region parameters (`entry_address`, `stop_address`, `excluded_ranges`, `call_map`, `absorbed_addresses`, `return_addresses`, `retval_var`, `is_function_body`), preserving default whole-program behavior unchanged.
   - In `_structure_range()`, `Pattern A0` (guarded rotated `while`) and `Pattern A` (natural loop header) execute *before* call-site / absorbed-address handling so a loop whose header begins with call argument setup or a call jump still enters `WhileNode`.
   - When `loop.header.instructions[:-1]` contains call/absorbed/return instructions (e.g. `while helper(i) < n:`), `CFGStructurer` safely keeps the `while True:` + `CallNode` + `if cond: break` form instead of emitting raw `InstructionNode`s.
   - Excluded `(jump_target - 1)` addresses in `_call_map` and `_return_addresses` from `has_else` skip-else detection, and fixed `for outer_loop in loop_stack[:-1]` multi-level jump loop exit (`is_outer_uncond`) so unconditional multi-level jumps do not fall through.
   - In `_detect_loops()`, natural loop fallthrough `next_addr` skips `excluded_ranges`.

3. **`FunctionAnalyzer` Consolidation (`mlog/decompiler/function_analyzer.py`)**:
   - Replaced the ~300-line duplicate `FunctionAnalyzer._structure_range()` with `build_region_cfg()` + `CFGStructurer` in `_reconstruct_function()` and `_reconstruct_global_code()`.
   - Preserved `DataflowTransformer` gating (`if structured.is_fully_structured`) so `UnstructuredNode` regions retain exact instruction addresses, and propagated `is_fully_structured` / `unstructured_reasons` accurately to `FunctionProgram`.

---

## 3. Before / After Loop Reconstruction Examples

### Example 1: `for i in range(n)` inside a function
```python
# After E1 (matches top-level CFGStructurer output)
def sum_range(n):
    s = 0
    i = 0
    while i < n:
        s = s + i
        i = i + 1
    return s
```

### Example 2: Leading `if cond: continue` inside `for` and `while True`
```python
# After E1
def sum_skip(n):
    s = 0
    i = 0
    while i < n:
        if i == 2:
            pass
        else:
            s = s + i
        i = i + 1
    return s

def wait_skip(n):
    i = 0
    s = 0
    while True:
        if i < 2:
            i = i + 1
            continue
        if i >= n:
            break
        s = s + i
        i = i + 1
    return s
```

### Example 3: `if/elif/else` recovery in `tests/corpus/compiler_generated/multi_func_math.mlog`
`CFGStructurer` recovers the exact original `if val < low: return low; elif val > high: return high; return val` structure (matching `multi_func_math.py`), reducing recompiled output from 22 to 21 instructions.

---

## 4. Regression & Verification Coverage

- **32-file Hardening Corpus**: `32/32` decompile cleanly to valid Python AST; `30/32` recompile (`2` intentional recursion rejections per ADR-003); `23/32` fully structured (`9` intentional `UnstructuredNode` fallbacks for irreducible/cross-boundary/gap CFGs).
- **E1 Function-Loop Matrix**: `22/22` test variants (`optimize=False` and `optimize=True`) across `range(n)`, `range(a, b, step)` positive/negative, `while`, leading/trailing `continue`, nested loops, multiple exits, calls in loops, and early returns structure with `is_fully_structured=True` and roundtrip cleanly.
- **Pure-Python Suite**: `tests/test_milestone_e_decompiler.py` (11 unit tests with AST structural assertions, `UnstructuredNode` irreducible function fallback, `SourceMap` coverage, and `build_region_cfg` unit verification).
- **Mindustry `v160.7` JVM Differential Suite**: `tests/test_milestone_e_jvm.py` (4 differential test methods verifying `vars`, `memory`, `text_buffer`, and `halted` parity across `optimize=False/True` and top-level vs function equivalence).

---

## 5. Remaining Limitations

- **Nested `continue` inside `for i in range(...)` lowered to `while`**: Because the decompiler's structured IR represents both `for` and `while` loops via `WhileNode` (with the step increment `i = i + 1` at the bottom of the loop body), a `continue` nested inside an inner `if` that jumps over trailing statements directly to `op add i i 1` cannot be emitted as Python `continue` (which would skip `i = i + 1`). Following the Zero Guessing contract, `CFGStructurer` preserves such jumps as `UnstructuredNode` rather than duplicating the increment or synthesizing a flag variable.
- **Direct-destination `return expr` (`op add __retval_fn ...`)**: When `compile_return()` folds an arithmetic operation directly into `__retval_<fn>` without a trailing `set __retval_<fn>`, `ReturnNode` collapsing only pops preceding `set` instructions, leaving `__retval_<fn> = ...; return` (valid, recompilable, and semantically identical).
