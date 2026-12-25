# Milestone D1 — Decompiler Correctness Remediation

- **Date**: 2026-12-20
- **Baseline Commit**: `d3111f1` (`main`, Milestone C)
- **Target Engine**: Mindustry v8 (`v160.7`, commit `17012d61d`, `archash=7445105cd2`)
- **Modules Modified**:
  - `mlog/decompiler/dataflow.py` / `src/decompiler/dataflow.py` (synchronized byte-for-byte)
  - `mlog/decompiler/structurer.py` / `src/decompiler/structurer.py` (synchronized byte-for-byte)

---

## 1. D1.1 — Dataflow Latch Temporary Handling (`dataflow.py`)

### Symptom & Reproduction
For programs containing `for i in range(0, n + 1):` when structured as an entry-guarded loop (`if i < __tmpK: while True: ... if i >= __tmpK: break`, e.g., inside user functions via `FunctionAnalyzer` or inside `CFGStructurer` when an internal header jump prevents rotated loop fusion), the decompiler emitted an unassigned `tmp_val_*` at the loop latch:

```python
if i < n + 1:
    while True:
        ...
        if i >= tmp_val_0:
            break
```

Both `optimize=False` and `optimize=True` compiled and executed the original MLOG identically on Mindustry `v160.7`, whereas the decompiled output read an uninitialized `tmp_val_*` (runtime `'null'` / `0.0`), terminating the loop early on recompilation.

### Root Cause
In `DataflowTransformer._count_global_uses()` and `_count_global_defs()` (`mlog/decompiler/dataflow.py`), the counters called `get_node_uses(node)` and `get_node_defs(node)` on top-level nodes without recursing into nested structured blocks. Because `get_node_uses(IfNode)` and `get_node_uses(WhileNode)` return a flattened `Set[str]` unioning `condition_expr` and all nested statements, multiple uses of the same temporary across an outer `IfNode`/`WhileNode` condition and an inner loop latch (or across `then_body`/`else_body` or multiple expression operands) collapsed into a single set element (`use_counts["__tmp*"] == 1`).

`_optimize_scope()` then proved `def_counts == 1` and `use_counts == 1`, matched `target in get_expr_variables(target_node.condition_expr)`, substituted `n + 1` into the outer guard `IfNode.condition_expr` **only**, and deleted the `AssignNode` defining `__tmp*`, leaving the nested latch `if i >= tmp_val_0: break` unbound.

Additionally, `get_node_defs()` and `get_node_uses()` did not inspect `UnstructuredNode.instructions`, allowing unsafe inlining across reads/writes inside unstructured regions.

### Fix
1. Updated `_count_global_uses()` to recursively traverse `IfNode` (`condition_expr`, `then_body`, `else_body`), `WhileNode` (`condition_expr`, `body`), `UnstructuredNode` (`instructions`), and leaf expressions (`count_expr`), counting every variable read occurrence without collapsing nested scopes via `Set`.
2. Updated `_count_global_defs()` to recursively traverse `IfNode`, `WhileNode`, and `UnstructuredNode` instruction definitions.
3. Added `UnstructuredNode` support to `get_node_defs()` and `get_node_uses()` so intervening read/write guards remain sound in scopes containing raw regions.

With this fix, loop-invariant bound temporaries shared between an outer entry guard and an inner loop latch report `use_counts >= 2`, preserving `tmp_val_0 = n + 1` before `if i < tmp_val_0:` while still inlining true single-use temporaries (such as top-level rotated `while i < n + 1:`).

---

## 2. D1.2 — Structurer Missing Location Argument (`structurer.py`)

### Symptom & Reproduction
Conditional branches targeting a terminal address (`jump_target >= n_instructions`) inside a nested scope whose `stop_address < jump_target - 1` (notably inside the `then` branch of an `if ... else ...` block) triggered:

```text
# [UNSTRUCTURED REGION]: Structuring fallback: MlogInstruction.__init__() missing 1 required positional argument: 'loc'
```

Additionally, when a conditional branch inside an `if` without `else` targeted `n_instructions` while `stop_address == n_instructions - 1`, the `jump_target <= stop_address + 1` branch matched before `jump_target >= self.n_instructions`, misclassifying a terminal exit jump as an enclosing branch fallthrough and executing trailing instructions after `stop_address` on the taken path.

### Root Cause
1. At `mlog/decompiler/structurer.py:1080`, `MlogInstruction(address=instr.address, opcode="end", args=[])` omitted the required `loc` (`SourceLocation`) field (unlike the unconditional-jump terminator at line 885, which correctly passes `args=(), loc=instr.loc, raw_text="end"`).
2. In the `if jump_target > stop_address:` dispatch, `if jump_target <= stop_address + 1:` preceded `if jump_target >= self.n_instructions and not loop_stack:`. Because `deferred_else_target` is always strictly less than `n_instructions` when an `else` body exists, a target `>= n_instructions` can never be an enclosing `else` boundary.

### Fix
1. Reordered the checks in `CFGStructurer._structure_range()` so `if jump_target >= self.n_instructions and not loop_stack:` is evaluated before `if jump_target <= stop_address + 1 and jump_target < self.n_instructions:`.
2. Constructed the synthetic terminator using `MlogInstruction(address=instr.address, opcode="end", args=(), loc=instr.loc, raw_text="end")`, preserving valid `SourceLocation` provenance and `SourceMap` coverage.

---

## 3. D1.3 — Regression Coverage & Remaining Limitations

### New Tests Added
- [`tests/test_milestone_d_decompiler.py`](../../../tests/test_milestone_d_decompiler.py): 11 unit tests verifying D1.1 (`for i in range(0, n + 1):` inside functions and top-level for both `optimize=False` and `optimize=True`, nested `IfNode`/`WhileNode` dataflow counting, `UnstructuredNode` def/use guards), D1.2 (conditional branches targeting `n_instructions` at `else` boundaries and `stop_address == n_instructions - 1`, `SourceMap` address coverage), and D1.3 structure/roundtrip coverage (`range()` expressions, nested loops, `break`/`continue`, `UnstructuredNode`).
- [`tests/test_milestone_d_jvm.py`](../../../tests/test_milestone_d_jvm.py) (registered in [`run_tests.py`](../../../run_tests.py)): 5 Mindustry `v160.7` JVM differential test methods comparing original vs decompiled->recompiled execution (`vars`, `memory`, `text_buffer`, `halted`) across `for i in range(0, n + 1):` (`n in (-1, 0, 4)` and memory-read bounds), terminal conditional branches, nested loops with `break`/`continue`, functions with multiple `return` sites and `if/elif/else`, and `UnstructuredNode` forward jumps.

### Remaining Limitations
- `FunctionAnalyzer._structure_range()` (used when user-defined `def` functions are present) still represents guarded rotated loops as `if i < bound: while True: ... if i >= bound: break` rather than fusing them into `while i < bound:` (as `CFGStructurer` does), and still assumes a conditional jump sitting directly at a loop header's start address exits the loop when its latch targets that address (so `if cond: continue` as the first statement of a loop inside a function-bearing program can mis-structure in `FunctionAnalyzer`). Neither affects semantic roundtrip of the D1.1/D1.2 cases, and `FunctionAnalyzer` consolidation with `CFGStructurer` remains a candidate for future work.
