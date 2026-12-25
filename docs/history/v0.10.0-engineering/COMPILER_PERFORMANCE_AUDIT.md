# Compiler Performance Audit & Optimization Roadmap

- **Date**: 2026-12-20
- **Repository**: `mlog-py` (`https://github.com/annguyen2k8/mlog-py`)
- **Verified HEAD**: `f976559` (`main`, tracking `origin/main`)
- **Target Engine**: Mindustry v8 (`v160.7`, commit `17012d61d`, `archash=7445105cd2`)
- **Scope**: Research, profiling, benchmarking, and optimization roadmap only (no compiler behavior modified).

---

## 1. Repository Baseline (Verified)

All historical claims from the prior milestone were independently re-verified against the working repository:

| Check | Verified Result |
| :--- | :--- |
| **Repository Root** | `/data/data/com.termux/files/home/mlog-project/mlog-py` |
| **Branch / Remotes** | `main` tracking `origin/main` (`https://github.com/annguyen2k8/mlog-py`) |
| **HEAD Commit** | `f976559` — `docs(handoff): record JVM verification, cleanup fixes, and full green suite results` |
| **Recent History** | `7d2708c` (loop rotation + decompiler recovery) → `e84c55a` (JVM observability + differential suite) → `0273996` (test cleanup) → `f976559` (handoff docs) |
| **Working Tree** | Clean at audit start (no uncommitted changes) |
| **`mlog/` vs `src/` Sync** | Verified via `diff -rq mlog src`: all compiler, optimizer, emitter, parser, validator, allocator, and decompiler source modules are byte-for-byte identical. Intentional differences are limited to package entrypoints/shims (`src/__init__.py` forwards `src.<mod>` to `mlog.<mod>` via `sys.modules`), `mlog/__main__.py`, `mlog/py.typed`, `mlog/__init__.pyi`, and `src/mlog.pyi`. Any future compiler edit **must** keep `mlog/<file>` and `src/<file>` synchronized byte-for-byte. |
| **JVM Harness** | `python3 tools/build_harness.py --test` passed (`Sanity test passed! Assembled 3 instructions cleanly.`) against live Mindustry `v160.7` (`OpenJDK 21.0.13.1`, `Python 3.14.10`). |
| **Fast Test Suite** | `python3 run_tests.py --fast` → **1216 / 1216 passed**, 0 skipped, 0 failures, 0 errors (`140.87s`). |
| **Full / JVM Baseline** | Prior verified baseline on `f976559`: `--jvm` `651/651`, `--all` `1867/1867`. Live Mindustry v160.7 `LExecutor` execution was also directly verified across all 18 benchmark workloads and 6 A/B experiments during this audit. |

---

## 2. Compiler Architecture Overview

### 2.1 End-to-End Compilation Pipeline

In `mlog/__init__.py::compile_py()`, compilation executes six sequential stages:

```text
Python Source (.py)
  │
  ├─ Stage 0: transform_comments_to_print()   [mlog/comments.py]
  │    Regex pragma check; opt-in tokenize pass when comments_to_print=True.
  │
  ├─ Stage 1: parse_and_validate()            [mlog/parser.py]
  │    ast.parse() + ASTValidator (NodeVisitor):
  │    • Scans module imports & calls extract_int_enums()
  │    • Enforces AST whitelist via generic_visit()
  │    • Validates intrinsics, unpacking, content refs, f-strings
  │
  ├─ Stage 2: Compiler.compile()              [mlog/compiler.py, 6,632 LOC]
  │    • Calls extract_int_enums() a second time
  │    • Optional AST ConstantFolder (ast.NodeTransformer)
  │    • Re-scans module imports & pre-allocates top-level Arrays (allocator.py)
  │    • Rejects recursion (_reject_recursive_functions)
  │    • Lowers AST → flat symbolic IRNode list (IRLabel, IRSet, IROp, IRJump, IRRaw)
  │
  ├─ Stage 3: PassThroughOptimizer.optimize() [mlog/optimizer.py, 32 LOC]
  │    • Currently a NO-OP (`return list(instructions)`).
  │    • `compile_py(..., optimize=True)` is accepted in API signature but ignored.
  │
  ├─ Stage 4: Emitter.emit()                  [mlog/emitter.py, 92 LOC]
  │    • Pass 1: Maps IRLabel → 0-indexed instruction address (0 slots emitted)
  │    • Pass 2: Resolves jump targets & __ret_<fn> labels; enforces <=1000 instrs, <=500 jumps
  │
  └─ Stage 5: MlogValidator.validate()        [mlog/validator.py, 218 LOC]
       • Re-splits emitted text into lines and runs character-by-character
         tokenize_mlog_line() to check opcode arity, token limit (<=16), and jump syntax.
```

### 2.2 Current Loop Codegen Architecture (`7d2708c`)

`Compiler._compile_loop()` (`mlog/compiler.py:6065–6146`) unifies `for` and `while` lowering into three provably-sound layouts:
1. **Infinite / constant-true `while`**: `start: BODY; jump start always 0 0` (no redundant guard).
2. **Rotated post-test (`rotate=True`)**:
   - **Pure post-test (`guaranteed_entry=True`)**: statically non-empty `for i in range(start, stop, step)` emits `body: BODY; latch: op add i i step; jump body <cond> i stop` (1 jump per iteration, 0 pre-entry guard).
   - **Guarded post-test (`guaranteed_entry=False`)**: dynamic-bound / zero-iter / dynamic-step `for` loops and pure rotatable `while` loops (bounded by `_MAX_ROTATE_COND_EXTRA_INSTRS = 2`).
3. **Pre-test fallback (`rotate=False`)**: side-effecting / call / `read` / `sensor` / `is not` conditions where duplicating the condition at the latch would alter semantics or not save a jump.

**Key observation**: While user-written `for`/`while` loops are now rotated, compiler-synthesized loops (specifically `BlockArray.fill()` at `mlog/compiler.py:1716–1730`) were not migrated to `_compile_loop()` and still emit unrotated pre-test loops with a redundant bound register.

---

## 3. Profiling & Benchmarking Methodology

### 3.1 Environment
- **Platform**: Linux `aarch64` (Termux on Android)
- **Python**: `Python 3.14.10`
- **JVM**: `OpenJDK 21.0.13.1` executing compiled Mindustry `v160.7` `LExecutor` (`MindustryHarness`) at standard Logic Processor rate (`ipt = 8` instructions/tick, `max_steps` up to `10,000`).

### 3.2 Measurement Protocol
1. **Compiler Execution Time (Host-Side)**:
   - Warmup run followed by `25` timed iterations (`15` for `examples/compiler/`) using `time.perf_counter()`.
   - Reported as **median milliseconds** broken down by pipeline stage: `comments`, `parse_validate`, `compile_ir`, `optimize`, `emit`, `validate_mlog`, and `total`.
   - Detailed function-level attribution via `cProfile` (`50` iterations of the `large_850_instr` workload, `3,611,201` function calls).
2. **Generated MLOG Quality (Static)**:
   - Instruction count, jump count, unique `__tmp*` register count, and automated pattern counts for:
     - `NegS`: `op sub <dest> 0 <positive_literal>` (unfolded negative numeric literals)
     - `Copy`: `op ... __tmpK ...; set <x> __tmpK` (redundant temporary copy chains)
     - `Dead`: unreachable instructions immediately following unconditional terminators (`jump always`, `stop`, `end`, `set @counter`)
     - `CJmp`: conditional jumps comparing two compile-time constants (`jump L equal 0 0` / `jump L equal 1 0`)
3. **Generated MLOG Runtime Performance (Target-Side JVM)**:
   - Executed directly on Mindustry `v160.7` via `run_with_mindustry()`.
   - Recorded exact `steps` (`RUN_OK:<steps>`), simulated `ticks`, `halted` status, and observable final registers/memory.
4. **Empirical A/B Verification (Zero Compiler Modification)**:
   - For the top 5 runtime optimization candidates, semantically equivalent target MLOG was executed side-by-side against current compiler output on Mindustry `v160.7` `LExecutor` to measure exact step/tick reductions and prove output equivalence (`vars`, `memory`, `halted`).

---

## 4. Benchmark Results

### 4.1 Synthetic & Real-World Benchmark Suite (7 Categories)

| Category | Workload | Compile (ms) | Instrs | Jumps | Unique `__tmp` | JVM Steps | JVM Ticks | `NegS` | `Copy` | `Dead` | `CJmp` |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1. Small | `small_arith` | 1.132 | 9 | 0 | 3 | 9 | 2 | 1 | 0 | 0 | 0 |
| 1. Small | `small_reactor_safety` | 1.140 | 8 | 3 | 0 | 6 | 1 | 0 | 0 | 0 | 0 |
| 2. Large | `large_850_instr` (436 emitted) | 42.135 | 436 | 126 | 128 | 409 | 52 | **51** | 0 | 0 | 0 |
| 3. Nested | `nested_loops_2d` | 1.409 | 13 | 4 | 2 | 613 | 77 | 0 | 0 | 0 | 0 |
| 3. Nested | `nested_while_for` | 1.656 | 12 | 3 | 2 | 292 | 37 | 1 | 0 | 0 | 0 |
| 4. Ranges | `range_static_pos` | 0.877 | 6 | 1 | 0 | 153 | 20 | 0 | 0 | 0 | 0 |
| 4. Ranges | `range_static_neg` | 0.903 | 7 | 1 | 1 | 154 | 20 | 1 | 0 | 0 | 0 |
| 4. Ranges | `range_dynamic_stop` | 0.869 | 8 | 2 | 0 | 155 | 20 | 0 | 0 | 0 | 0 |
| 4. Ranges | `range_dynamic_step` | 1.021 | 15 | 8 | 0 | 109 | 14 | 0 | 0 | 0 | 0 |
| 5. Arrays | `array_block_fill_64` | 1.855 | 18 | 4 | 4 | 391 | 49 | 0 | 0 | 0 | 0 |
| 5. Arrays | `array_bank_fill_256` | 1.070 | 8 | 2 | 2 | 1029 | 129 | 0 | 0 | 0 | 0 |
| 5. Arrays | `array_offset_augassign` | 1.975 | 21 | 3 | 6 | 486 | 61 | 0 | 0 | 0 | 0 |
| 5. Arrays | `array_local_vs_block` | 1.514 | 16 | 0 | 0 | 16 | 2 | 0 | 0 | 0 | 0 |
| 6. Control Flow | `cf_if_elif_break_continue` | 1.587 | 19 | 10 | 2 | 285 | 36 | 0 | 0 | **3** | 0 |
| 6. Control Flow | `cf_boolop_value_and_cond` | 2.183 | 28 | 6 | 11 | 668 | 84 | 0 | **6** | 0 | 0 |
| 6. Control Flow | `cf_const_branches_dead_code` | 1.680 | 13 | 5 | 0 | 123 | 16 | 0 | 0 | 0 | **4** |
| 6. Control Flow | `cf_functions_loop` | 4.187 | 35 | 7 | 7 | 640 | 80 | 0 | **4** | **1** | 0 |
| 7. Real-World | `realworld_base_controller` | 6.878 | 60 | 19 | 2 | 1090 | 137 | 0 | 0 | **1** | 0 |

### 4.2 Repository Examples (`examples/compiler/`)

| Example File | Compile (ms) | Instrs | Jumps | Unique `__tmp` | Notable Redundancies |
| :--- | ---: | ---: | ---: | ---: | :--- |
| `arithmetic.py` | 1.165 | 12 | 1 | 6 | **2** `BoolOp` temp copy chains (`flag = z > 50 and x != y` takes 6 instrs, 3 temps) |
| `array_memory.py` | 2.682 | 20 | 2 | 7 | 7 unique temps (never recycled) |
| `aug_assign.py` | 3.141 | 37 | 3 | 14 | 14 unique temps (reusing `cur_val` in `arr[i] += v` cuts temp count) |
| `beta_block_array.py` | 1.753 | 17 | 3 | 5 | Pre-test `BlockArray.fill(0)` loop + redundant `set __tmp1 16` |
| `functions.py` | 1.140 | 11 | 2 | 1 | **1** `return` temp copy (`op add __tmp0 prod c; set __retval_multiply_add __tmp0`) |
| `unit_operations.py` | 3.221 | 19 | 4 | 1 | Clean |
| `nested_loops.py` | 1.740 | 12 | 5 | 0 | Clean (post-test rotated) |
| `for_loop.py` | 1.133 | 9 | 5 | 0 | Clean (post-test rotated) |
| `while_loop.py` | 1.446 | 11 | 6 | 0 | Clean (guarded rotated) |

### 4.3 Compiler-Side Stage Breakdown (Median ms)

| Workload | Total | `comments` | `parse_validate` | `compile_ir` | `optimize` | `emit` | `validate_mlog` |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `small_arith` (9 instrs) | 1.132 | 0.011 (1.0%) | 0.553 (48.8%) | 0.423 (37.4%) | 0.004 (0.4%) | 0.030 (2.7%) | 0.081 (7.2%) |
| `realworld_base_controller` (60 instrs) | 6.878 | 0.012 (0.2%) | 2.835 (41.2%) | 2.680 (39.0%) | 0.007 (0.1%) | 0.129 (1.9%) | 0.516 (7.5%) |
| `large_850_instr` (436 instrs) | **42.135** | 0.013 (0.03%) | **20.236 (48.0%)** | **16.088 (38.2%)** | 0.017 (0.04%) | 1.026 (2.4%) | **4.234 (10.0%)** |

**`cProfile` Hotspots (`50 × large_850_instr`, `4.666s` total, `3,611,201` calls):**

| Function | Calls | `tottime` (s) | `cumtime` (s) | Share of Total | Root Cause |
| :--- | ---: | ---: | ---: | ---: | :--- |
| `{built-in method builtins.isinstance}` | 1,175,800 | 0.562 | 0.562 | 12.0% | `ASTValidator.generic_visit` allocates a 38-element `allowed_nodes` tuple and runs `isinstance(node, tuple)` on every AST node |
| `ast.NodeTransformer.generic_visit` | 110,150/50 | 0.440 | 1.279 | 27.4% | Full second AST traversal by `ConstantFolder` |
| `mlog/parser.py:303(generic_visit)` | 68,850/50 | 0.335 | 1.285 | 27.5% | Per-node tuple construction + `isinstance` whitelist check |
| `mlog/validator.py:88(tokenize_mlog_line)` | 21,800 | 0.248 | 0.304 | 6.5% | Character-by-character Python re-tokenization of already-structured IR output |
| `mlog/parser.py:177(get_loc)` | 50,000 | 0.171 | 0.414 | 8.9% | Eager `SourceLocation` dataclass allocation on every expression/statement even when unused |

### 4.4 Empirical A/B Runtime Experiments (Mindustry v160.7 JVM)

| Optimization Candidate | Static Instrs (Base → Opt) | JVM Steps (Base → Opt) | JVM Ticks (Base → Opt) | Step Delta | Output Equiv |
| :--- | :---: | :---: | :---: | :---: | :---: |
| 1. `BlockArray.fill(7)` 256-slot (post-test + const bound) | 8 → 6 (-25.0%) | 1029 → 771 | 129 → 97 | **-25.1%** | `True` |
| 2. Negative literal folding (`-1` in `range(50,0,-1)` & expr) | 9 → 7 (-22.2%) | 254 → 203 | 32 → 26 | **-20.1%** | `True` |
| 3. Function call/return direct-dest + copy elimination | 19 → 15 (-21.1%) | 754 → 555 | 95 → 70 | **-26.4%** | `True` |
| 4. Value-context `BoolOp` direct-dest (`a = i > 5 and i < 25`) | 13 → 10 (-23.1%) | 460 → 316 | 58 → 40 | **-31.3%** | `True` |
| 5. Constant branch & dead-code elimination (`if`/`while` const) | 12 → 6 (-50.0%) | 303 → 153 | 38 → 20 | **-49.5%** | `True` |
| 6. Dead `jump always` pruning after `break`/`continue` | 19 → 16 (-15.8%) | 285 → 285 | 36 → 36 | 0% (static size) | `True` |

---

## 5. Identified Bottlenecks

### Part A: Generated MLOG Runtime & Code-Size Bottlenecks (Highest Impact)

Because Mindustry processors have a hard **1,000-instruction / 500-jump limit** and execute at a fixed **instructions-per-tick (IPT)** budget (2 IPT Micro, 8 IPT Logic, 25 IPT Hyper), every eliminated instruction inside a loop directly reduces in-game latency (ticks) and frees scarce instruction slots.

1. **Unrotated `BlockArray.fill()` with Redundant Bound Register (`mlog/compiler.py:1716–1730`)**:
   - Emits a pre-test loop (4 instructions/iter) and allocates an extra temporary register `end_var` (`set __tmp1 256`) even though `arr.size > 4` is statically guaranteed non-empty and `end_addr` is a compile-time integer constant.
2. **Unfolded Negative Numeric Literals (`mlog/compiler.py:640–653, 1067–1086`)**:
   - `ConstantFolder.visit_UnaryOp` intentionally skips `ast.USub`, and `compile_expr` lowers every `-N` to `op sub __tmpK 0 N`. Mindustry v160.7 natively parses negative numeric literals (`-1`, `-3.14`, `-9007199254740991`) in all value positions (only `-2**63` requires the existing `op shl dest 1 63` workaround). In `large_850_instr`, 51 of 436 instructions (11.7%) are redundant `op sub __tmpK 0 N`.
3. **Value-Context `BoolOp` (`and` / `or`) Redundant Copies (`mlog/compiler.py:1142–1168`)**:
   - Compiles every operand without `target_dest`, copies each result into `accum`, and then copies `accum` into `target_dest`. `flag = z > 50 and x != y` emits 6 instructions and 3 temps instead of 3 instructions and 0 temps.
4. **Function Return & Call-Argument Copy Chains (`mlog/compiler.py:1783–1785, 6369–6372`)**:
   - `compile_return()` calls `self.compile_expr(node.value)` without `target_dest=f"__retval_{fn_name}"`, forcing `op ... __tmp0 ...; set __retval_fn __tmp0`.
   - User function calls evaluate every argument into a fresh temp before `set param __tmpK`, even when the parameter is not read by any subsequent argument, and emit self-copies `set p p` when argument name equals parameter name.
   - Calling a function inside an expression (e.g. `acc += fn(...)`) copies `__retval_fn` into `__tmpK` and then uses `__tmpK`, even when `__retval_fn` is consumed immediately before any other call to `fn`.
5. **No Constant-Condition Branch Pruning or Dead-Code Elimination (`mlog/compiler.py:5932–5958, 6148–6161`)**:
   - `if False:`, `if Config.DEBUG:` (where `Config.DEBUG == 0`), and `while False:` emit conditional jumps comparing two constants plus the entire dead body.
   - `compile_if()` unconditionally appends `jump if_end always 0 0` at the end of `if`/`elif` bodies even when the body already ends with `break`, `continue`, `return`, `stop()`, or `end()`.
6. **Inactive IR Optimizer (`mlog/optimizer.py:27–31`) & Monotonic Temporary Allocation (`mlog/compiler.py:927–931`)**:
   - `PassThroughOptimizer` performs zero IR-level cleanup (no fallthrough-jump removal, no jump threading, no unreachable-instruction pruning, no self-set elimination, no single-use temp copy propagation).
   - `new_temp()` increments `_temp_counter` monotonically for the entire module (`128` unique `__tmp*` registers in `large_850_instr`), never reusing dead temporaries across statements.

### Part B: Compiler-Side Execution Time Bottlenecks (Host Python)

1. **`ASTValidator.generic_visit` Per-Node Tuple Allocation (`mlog/parser.py:317–358`)**:
   - Rebuilds a 38–42 element tuple on every AST node and runs linear `isinstance(node, tuple)` checks — responsible for **~48%** of compile time (`parse_validate`) and **1.17M `isinstance` calls** in 50 runs of `large_850_instr`.
2. **Duplicate Module-Level Scans (`mlog/parser.py:218–272` & `mlog/compiler.py:6498, 6518–6567`)**:
   - `extract_int_enums()` and module import alias scanning are executed twice per compilation (once in `ASTValidator`, once in `Compiler.compile`). Also note `ASTValidator.visit_Return` is accidentally defined twice (`L298` and `L982`).
3. **Eager `SourceLocation` Allocation (`mlog/parser.py:177–191`)**:
   - `get_loc()` allocates a new `SourceLocation` dataclass on every expression/statement (50,000 allocations / 8.9% of total time in 50 runs).
4. **Text Re-Tokenization in `MlogValidator.validate` (`mlog/validator.py:88–150`)**:
   - Re-parses emitter output character-by-character in Python (~10% of total compile time on large programs) despite `Emitter` already holding structured `IRNode` objects.

---

## 6. Ranked Optimization Proposals

Proposals are ranked by **measurable runtime/size benefit-to-risk ratio**, prioritizing low semantic risk and high real-world Mindustry impact.

---

### Proposal 1 (Rank 1 — Quick Win, High Runtime Impact): Rotate `BlockArray.fill()` & Inline Constant Bound

- **Current Behavior**: `mlog/compiler.py:1716–1730` emits a 6-instruction pre-test loop with an extra `end_var` register (`set idx start; set end end_addr; loop: jump after greaterThanEq idx end; write val blk idx; op add idx idx 1; jump loop always 0 0`).
- **Identified Bottleneck**: Executes 2 jumps (4 instructions) per iteration and wastes 1 instruction + 1 temp register on `set end_var <const>`, despite `arr.size > 4` guaranteeing at least 5 iterations.
- **Proposed Optimization**: Emit a pure post-test loop with inline literal bound:
  ```mlog
  set __tmp0 <start_addr>
  fill_loop:
  write <val> <block> __tmp0
  op add __tmp0 __tmp0 1
  jump fill_loop lessThan __tmp0 <end_addr>
  ```
- **Expected Benefit**:
  - Static: **-2 instructions** (-33% of `fill()` code), **-1 jump**, **-1 temp register**.
  - Runtime (measured on JVM): **-25.1% steps** (`1029 → 771`) and **-24.8% ticks** (`129 → 97`) on a 256-slot `bank1.fill()`; saves `~514` steps / `64` ticks on a full 512-slot `bank1`.
- **Semantic Risks**: **Very low.** `arr.size > 4` is statically enforced by the `if arr.size <= 4:` branch immediately above, and `arr.base_offset + arr.size <= 512` is well within exact IEEE-754 integer range. Decompiler impact: pure post-test `for`/`while` loops are already recovered cleanly by `CFGStructurer`. Note `examples/compiler/beta_block_array.mlog` golden file will need updating.
- **Required Regression Tests**:
  - Unit tests verifying emitted post-test loop for `size=5`, `size=64`, `size=256`, and non-zero `base_offset`.
  - JVM differential test verifying all slots `[base_offset, base_offset + size)` equal `val` and adjacent slots are untouched.
  - Decompiler round-trip test on `beta_block_array.py`.
- **Benchmark Methodology**: Compare `array_block_fill_64` and `array_bank_fill_256` before/after on `run_with_mindustry()` for steps, ticks, and `memory` equality.

---

### Proposal 2 (Rank 2 — High Code-Size & Runtime Impact): Direct-Destination Lowering for `BoolOp`, `return`, and Non-Aliasing Call Arguments

- **Current Behavior**:
  - `compile_expr(ast.BoolOp)` (`L1142–1168`) always allocates `accum = self.new_temp()`, compiles operands without `target_dest`, emits `set accum v`, and finishes with `set target_dest accum`.
  - `compile_return()` (`L6369–6372`) compiles `node.value` without `target_dest=f"__retval_{fn_name}"`, emitting `op ... __tmp0 ...; set __retval_fn __tmp0`.
  - User function calls (`L1783–1785`) compile arguments without `target_dest=param_name` and emit `set param param` self-copies.
- **Identified Bottleneck**: Unnecessary temporary registers and `set` copy instructions on every value-context `and`/`or`, every computed `return`, and every function call with computed arguments.
- **Proposed Optimization**:
  1. In `compile_return()`: pass `target_dest=f"__retval_{fn_name}"` to `self.compile_expr(node.value, target_dest=retval_var)` (safe because `compile_expr` evaluates operands before writing `target_dest`).
  2. In `compile_expr(ast.BoolOp)`:
     - Always compile each operand directly into `accum` via `self.compile_expr(val, target_dest=accum)` (eliminates the inner `set accum __tmpK` copy on every operand).
     - When `target_dest is not None` and `target_dest` is **not referenced** (AST `Name` check) in `expr.values[1:]`, use `accum = target_dest` directly (preserves CRIT-02 aliasing safety while eliminating the final `set target_dest accum`).
  3. In user function calls: skip `IRSet(to=param_name, from_=arg_val)` when `arg_val == param_name`; pass `target_dest=param_name` when `param_name` does not appear in any remaining argument expression `args[i+1:]` (and is not read inside a nested call).
- **Expected Benefit** (measured on JVM):
  - Value-context `BoolOp`: **-23.1% instrs**, **-31.3% steps** (`460 → 316`), **-31.0% ticks** (`58 → 40`); cuts `examples/compiler/arithmetic.py` from 12 → 9 instrs.
  - Function call/return: **-21.1% instrs**, **-26.4% steps** (`754 → 555`), **-26.3% ticks** (`95 → 70`); cuts `examples/compiler/functions.py` from 11 → 10 instrs.
- **Semantic Risks**: **Low**, provided CRIT-02 aliasing rules are strictly preserved:
  - For `x = a and (x + 1)`, `x` appears in `values[1]`, so `accum` MUST remain a fresh temp (`__tmp`) rather than `x`.
  - For `f(b, a)` where `f` has params `(a, b)`, writing `a` directly before evaluating the second arg `a` would clobber it; only target `param_name` directly when `param_name` is provably not read by `args[i+1:]`.
  - For `return fn(x)`, `compile_call` already writes `__retval_fn` and then copies to `target_dest`; verify nested function call inside `return` does not clobber `__retval_<outer>`.
- **Required Regression Tests**:
  - CRIT-02 regression tests (`x = a and x`, `x = x or b`, `x = (x > 0) and (x < 10)`).
  - Parameter swap/aliasing tests (`def f(a, b): return a - b; r = f(b, a)`).
  - Nested call in `return` (`def g(x): return f(x) + 1`).
  - JVM differential tests + decompiler round-trip tests on `arithmetic.py` and `functions.py`.
- **Benchmark Methodology**: Measure `cf_boolop_value_and_cond`, `cf_functions_loop`, `examples/compiler/arithmetic.py`, and `examples/compiler/functions.py` on JVM.

---

### Proposal 3 (Rank 3 — High Impact, Moderate Test-Update Surface): Negative Numeric Literal Folding

- **Current Behavior**: `ConstantFolder.visit_UnaryOp` skips `ast.USub`, and `compile_expr` lowers `-1`, `-5`, `-3.14` to `op sub __tmpK 0 <lit>` (except `-2**63`, which lowers to `op shl dest 1 63`).
- **Identified Bottleneck**: Every negative constant in expressions, `select`, `write`, and `for i in range(N, 0, -1)` wastes 1 instruction, 1 runtime step per execution, and 1 temporary register. Accounts for **51 / 436 instructions (11.7%)** in `large_850_instr`.
- **Proposed Optimization**:
  - Fold `ast.UnaryOp(ast.USub, ast.Constant(v))` (for numeric `int`/`float`, non-bool, within safe IEEE-754 bounds and `v != 2**63`) directly to negative literal tokens (`-1`, `-3.14`) in `compile_expr` (or `ConstantFolder` when `fold_constants=True`), while keeping `-2**63 -> op shl dest 1 63` and `-x` (non-constant) as `op sub dest 0 x`.
  - Special-case `-0.0` (keep exact Mindustry behavior; `-0` formats as `0`).
  - In `compile_for()`, this automatically eliminates `op sub __tmp0 0 1` for `range(N, 0, -1)` and emits `op add i i -1` directly.
- **Expected Benefit** (measured on JVM):
  - `range(50, 0, -1)` + `s += i + (-1)`: **-22.2% instrs** (`9 → 7`), **-20.1% steps** (`254 → 203`), **-18.8% ticks** (`32 → 26`).
  - `large_850_instr`: **-51 instructions (-11.7%)** and **-51 unique temps**.
- **Semantic Risks**: **Low runtime risk, moderate existing-test coupling**:
  - Verified on Mindustry `v160.7` JVM: `set a -1`, `set b -3.14`, `set c -9007199254740991`, `op add d 10 -1` all assemble and execute identically.
  - Edge cases to guard: `-2**63` (`-9223372036854775808` must remain `op shl dest 1 63`), `~(-5)` bitwise invert, and `-True` (bool).
  - **Existing test expectations**: `tests/test_constant_folding.py:395` (`assertIn("op sub x 0 5", ...)`) and `tests/test_array.py:678` (`assertIn("op sub __tmp0 0 0.001", ...)`) currently assert the old `op sub` lowering and will need deliberate review/update if this policy changes. (Alternatively, scope Phase 1 to `compile_for` negative literal `step` first for zero test breakage, then generalize.)
- **Required Regression Tests**:
  - JVM differential tests for `-1`, `-3.14`, `-0`, `-9007199254740991`, `-2**63`, `~(-5)`, `range(10, 0, -1)`, `range(10, -5, -3)`, and `a + (-b)`.
  - Decompiler round-trip tests ensuring negative literals in `set`/`op`/`jump` decompile cleanly.
- **Benchmark Methodology**: Compare `range_static_neg`, `nested_while_for`, `small_arith`, and `large_850_instr` on JVM before/after.

---

### Proposal 4 (Rank 4 — High Code-Size & Runtime Impact on Config-Driven Code): Constant Branch Folding (`if` / `while`) & Unreachable Code Elimination

- **Current Behavior**:
  - `if 0:`, `if False:`, `if Config.DEBUG:` (IntEnum `0`), `if True:`, and `while False:` all emit conditional jumps and dead bodies.
  - `compile_if()` emits an unconditional `jump if_end always 0 0` even after a branch ending in `break`, `continue`, `return`, `stop()`, or `end()`.
- **Identified Bottleneck**: Wastes both static instruction budget (up to 15–50% in config-flagged or multi-`elif` code) and runtime steps on constant-folded guards inside loops.
- **Proposed Optimization**:
  1. In `compile_if()` (when `self.fold_constants` is enabled): if `node.test` is a constant numeric/bool/`None` literal (note: exclude string literals since Mindustry treats `""` as truthy!), compile ONLY the taken branch (`node.body` or `node.orelse`) with zero jumps.
  2. In `compile_while()`: if `node.test` is constant falsy (`0`, `0.0`, `False`, `None`), skip the loop body and compile only `node.orelse` (if any).
  3. In `compile_if()`: track whether the compiled `body` ended with an unconditional terminator (`IRJump(cond="always")`, `IRRaw(opcode in ("stop", "end"))`, `IRSet(to="@counter")`); if so, omit the unreachable trailing `jump end_label always 0 0`.
- **Expected Benefit** (measured on JVM):
  - `cf_const_branches_dead_code`: **-50.0% instrs** (`12 → 6`), **-49.5% steps** (`303 → 153`), **-47.4% ticks** (`38 → 20`).
  - `cf_if_elif_break_continue`: **-15.8% instrs** (`19 → 16`, removes 3 dead jumps).
  - `realworld_base_controller`: removes dead jump in `clamp_val`.
- **Semantic Risks**: **Low**, with two mandatory guards:
  - Never fold constant string truthiness (`if "":` is truthy in Mindustry `"" != 0`, unlike Python).
  - Do not prune dead branches if they contain invalid syntax/types that `ASTValidator` must still reject — since `ASTValidator` runs *before* `Compiler.compile()`, validation errors are preserved.
  - Do not strip `IntEnum` or top-level `Array` declarations (which are already prohibited inside loops/functions and pre-registered at module level).
- **Required Regression Tests**:
  - `if False:`, `if True:`, `if 0:`, `if 1:`, `if Config.DEBUG:` with `elif`/`else`, `while False:` with/without `else`.
  - String truthiness guard: `if "":` must NOT be folded away.
  - `if/elif/else` with `break`, `continue`, `return`, `stop()`, `end()` verified on JVM + decompiler round-trip (especially ADR-003/ADR-004 edge preservation).
- **Benchmark Methodology**: Measure `cf_const_branches_dead_code`, `cf_if_elif_break_continue`, and `realworld_base_controller` on JVM.

---

### Proposal 5 (Rank 5 — Foundational Architecture for Future Passes): Implement Opt-In/Default Sound IR Peephole & CFG Optimizer (`src/optimizer.py`)

- **Current Behavior**: `PassThroughOptimizer` in `mlog/optimizer.py` is a no-op; `compile_py(..., optimize=...)` does nothing.
- **Identified Bottleneck**: Cross-statement redundancies (jump-to-next-instruction, jump-to-unconditional-jump chains, dead instructions after terminators, `set x x`, single-use temp copy propagation, and monotonic `__tmp*` register proliferation) cannot be cleanly eliminated during single-pass AST lowering alone.
- **Proposed Optimization**: Implement a modular `IROptimizerPipeline` in `mlog/optimizer.py` (wired to `compile_py(optimize=...)`) with strictly local, provably-sound passes:
  1. **Dead-Code Elimination after Terminators**: drop non-label instructions immediately following `jump always`, `stop`, `end`, or `set @counter` until the next `IRLabel`.
  2. **Fallthrough Jump Elimination**: remove `IRJump(target=L, ...)` when `L` resolves to the very next non-label instruction.
  3. **Jump Threading**: if `IRJump(target=L1, ...)` targets a label `L1` whose first non-label instruction is `IRJump(target=L2, cond="always")` (and `L1 != L2`), retarget to `L2` (guarded against infinite self-loops).
  4. **Self-Copy & Single-Use Temp Peephole**: remove `set x x`; fold `IROp(op, __tmpK, a, b); IRSet(x, __tmpK)` → `IROp(op, x, a, b)` when `__tmpK` has no other uses and no label intervenes.
  5. **Optional Temp Register Recycling (Liveness-Scoped)**: reuse dead `__tmp*` register names across independent statements (cuts `large_850_instr` from `128` unique temps to `~4–6`).
- **Expected Benefit**:
  - Consolidates static size reductions across all control-flow and expression patterns (especially nested `if`/`elif`/`and`/`or` and `allow_functions=True`).
  - Dramatically reduces `LExecutor.vars[]` variable-table clutter on large programs (`128` → `<10` temps).
  - Unlocks future passes (e.g., safe algebraic simplification, CSE within basic blocks) without bloating `compiler.py`.
- **Semantic Risks**: **Medium** if implemented carelessly; **Low** if restricted to the 5 provably-sound rules above:
  - Must NEVER fold across `IRLabel` boundaries (a jump could land in the middle).
  - Must NEVER eliminate or reorder side-effecting `IRRaw` instructions (`read`, `write`, `sensor`, `control`, `print`, `wait`, `draw`, etc.).
  - Must preserve `__ret_<fn>` label targets stored in `IRSet(to="__ret_...", from_=label)` — never delete labels referenced by `IRSet`!
  - Must verify decompiler round-trip compatibility (ADR-003/ADR-004): jump threading must not break structured loop/if recovery.
- **Required Regression Tests**:
  - Dedicated `tests/test_ir_optimizer.py` testing each pass in isolation and combined, including label-referenced `IRSet` preservation (`allow_functions=True`), infinite-loop jump-threading termination, and side-effect preservation.
  - Full `run_tests.py --all` (1867 tests, including all 651 JVM tests and decompiler round-trip tests) with optimizer enabled.
- **Benchmark Methodology**: Run the full 18-workload + 15-example suite comparing `optimize=False` vs `optimize=True` on instruction count, unique temps, JVM steps/ticks, and exact output equivalence.

---

### Proposal 6 (Rank 6 — Compiler-Side Execution Time): Host Compiler Pipeline Speedup (`ASTValidator`, Deduplicated Scans, Direct IR Validation)

- **Current Behavior**: Compiling `large_850_instr` (436 instructions) takes `42.1 ms` (`parse_validate` 48.0%, `compile_ir` 38.2%, `validate_mlog` 10.0%).
- **Identified Bottleneck**:
  1. `ASTValidator.generic_visit` (`mlog/parser.py:317–358`) constructs a 38–42 element tuple on every AST node and calls `isinstance(node, tuple)` (1.17M calls / 27.5% of total compile time).
  2. `extract_int_enums()` and module import alias scanning run twice (`parser.py` + `compiler.py`).
  3. `ASTValidator.visit_Return` is duplicated (`L298` and `L982`).
  4. `MlogValidator.validate` (`mlog/validator.py:88–150`) re-tokenizes emitted text character-by-character (~10% of total compile time).
- **Proposed Optimization**:
  1. Hoist `_ALLOWED_NODE_TYPES` and `_ALLOWED_NODE_TYPES_WITH_FUNCS` to module-level `frozenset` constants and replace `isinstance(node, allowed_nodes)` with `type(node) in allowed_types` (O(1) hash lookup, zero per-node allocation).
  2. Pass the already-extracted `NamedConstantRegistry` and import alias maps from `parse_and_validate()` into `Compiler` (or attach to a lightweight validation result) to eliminate duplicate module walks. Remove the dead duplicate `visit_Return`.
  3. Add a fast IR-level validation path in `MlogValidator.validate_ir(ir, label_table)` for `compile_py()` (keeping `MlogValidator.validate(mlog_text)` for external string validation) to avoid character-by-character re-tokenization of compiler-emitted lines.
- **Expected Benefit**:
  - **~30–45% reduction in host compilation time** on large programs (`42 ms → ~23–28 ms` on `large_850_instr`), with **zero change** to emitted MLOG bytes.
- **Semantic Risks**: **Very low.** Pure host-side refactoring; emitted MLOG must be 100% byte-for-byte identical. Only watch that `type(node) in frozenset` matches exact AST node classes (all Python `ast` nodes in the whitelist are concrete leaf classes, not base classes).
- **Required Regression Tests**:
  - Byte-for-byte output equivalence test across all `examples/compiler/*.py` and `tests/`.
  - All error-reporting tests (line/column accuracy in `CompileError` and `ValidationError`).
- **Benchmark Methodology**: Re-run the 25-iteration median stage timer and `cProfile` on `large_850_instr`, `realworld_base_controller`, and `examples/compiler/`.

---

## 7. Risks & Recommended Implementation Order

### Cross-Cutting Invariants to Guard
1. **Zero-Guessing Decompiler Contract**: Every codegen change must be verified against the decompiler test suite and round-trip tests (ADR-003, ADR-004). Never weaken decompiler soundness to accommodate an optimization.
2. **Mindustry v160.7 Semantic Parity**: All optimizations touching arithmetic, truthiness, `null`, `NaN`/`Infinity`, or control flow must be verified via differential execution on real Mindustry `v160.7` `LExecutor` (not just Python VM).
3. **`mlog/` ↔ `src/` Synchronization**: Every change to `mlog/*.py` must be mirrored byte-for-byte to `src/*.py` and verified with `diff -q`.

### Recommended Implementation Roadmap

| Milestone | Scope | Risk | Expected Gain | Verification Gate |
| :--- | :--- | :--- | :--- | :--- |
| **Milestone A** (Immediate Next) | **Proposals 1 + 2**: Rotate `BlockArray.fill()` + direct-dest lowering for `return`, value-context `BoolOp`, and non-aliasing call args | Very Low | **-25% steps** on `fill()`; **-26–31% steps** on `BoolOp` & function loops; **-20–25% instrs** | `run_tests.py --all` (1867+ tests) + new JVM differential tests + `diff -q mlog src` |
| **Milestone B** | **Proposals 3 + 4**: Negative literal folding (`-N`) + constant branch folding (`if`/`while` const) + dead jump pruning after terminators | Low | **-11–50% instrs**; **-20–50% steps** on negative-step loops & config-guarded code | `run_tests.py --all` + update intentional `op sub x 0 5` unit expectations + JVM differential tests |
| **Milestone C** | **Proposal 5**: Sound IR Peephole & CFG Optimizer (`mlog/optimizer.py`) + temp register recycling | Medium | Cross-statement jump/copy cleanup; **>90% reduction** in `__tmp*` register count on large programs | `tests/test_ir_optimizer.py` + `run_tests.py --all` with `optimize=True` + decompiler round-trip suite |
| **Milestone D** | **Proposal 6**: Host compiler speedups (`ASTValidator` frozenset, deduplicated scans, `validate_ir`) | Very Low | **-30–45% compile time** on large programs, byte-identical output | Byte-for-byte golden diff + `cProfile` before/after + `run_tests.py --all` |
