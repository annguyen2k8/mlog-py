# Milestone C — IR Peephole & CFG Optimizer Architecture

- **Date**: 2026-12-20
- **Baseline Commit**: `038eef6` (`main`, Milestone B)
- **Target Engine**: Mindustry v8 (`v160.7`, commit `17012d61d`, `archash=7445105cd2`)
- **Modules**: `mlog/optimizer.py` / `src/optimizer.py`, wired into `mlog/__init__.py` / `src/mlog.py` (`compile_py(..., optimize=True)` and CLI `-O` / `--optimize`)

---

## 1. Optimizer Architecture & API Integration

`compile_py()` preserves its default `optimize: bool = False` contract (executing `PassThroughOptimizer`) to maintain backward compatibility with existing callers and public API contracts. Passing `optimize=True` (or `-O` / `--optimize` on the `compile` CLI subcommand) activates `IROptimizerPipeline`.

All opcode arity and operand-role classifications in `mlog/optimizer.py` are derived from the repository's Single Source of Truth (`mlog/validator.py::OPCODE_ARG_COUNTS`, `mlog/mlog_registry.py::UNARY_LOGIC_OPS`, and `mlog/metadata.py` signatures) without custom token maps.

### Global Safety Guard (`_has_unsafe_layout_dependencies`)

Before any layout- or register-transforming pass executes, the optimizer checks the symbolic IR list and conservatively returns the IR unmodified if any of the following hold:

1. Duplicate `IRLabel` definitions exist.
2. Any `IRJump` targets a numeric instruction address (explicit layout-dependent `jump(addr, ...)`).
3. Any instruction reads or writes `@counter` outside the compiler's structured `__ret_<fn>` function call/return protocol (where every write to `__ret_<fn>` is an `IRSet` from a defined `IRLabel` and `__ret_<fn>` has no other reads or writes).

---

## 2. Pass Ordering, Termination & Idempotence

`IROptimizerPipeline` executes in two deterministic phases:

### Phase 1 — Bounded Fixed-Point Peephole & CFG Simplification (`max_iterations = 8`)

1. **`SelfCopyEliminationPass` (C3.1)**: Removes redundant `IRSet(to=x, from_=x)` where `x` is a plain identifier (never `@` registers, literals, labels, or `IRRaw`).
2. **`SingleUseTempPropagationPass` (C3.2)**: Intra-block single-use `__tmpN` propagation, direct-destination copy folding, and dead pure temporary elimination.
3. **`SelfCopyEliminationPass` (C3.1)**: Cleans up any `set x x` exposed by copy propagation.
4. **`JumpThreadingPass` (C2)**: Conservative `A -> B -> C` jump threading across pure unconditional jump chains.
5. **`FallthroughJumpEliminationPass` (C1)**: Eliminates unconditional `IRJump(cond="always")` whose target label resolves to the immediately following non-label instruction (or EOF).

### Phase 2 — Liveness-Scoped Register Reuse (Single Pass)

6. **`TempRegisterReusePass` (C4)**: Runs once after Phase 1 reaches fixed point, renaming non-interfering `__tmpN` registers via deterministic greedy graph coloring.

### Termination & Idempotence Guarantees

- **Termination**: `SelfCopyEliminationPass`, `SingleUseTempPropagationPass`, and `FallthroughJumpEliminationPass` strictly decrease instruction count on every change. `JumpThreadingPass` resolves maximal acyclic chains in one pass and preserves original targets on closed unconditional cycles (`L1 -> L2 -> L1`), guaranteeing zero oscillation. Phase 1 stops immediately when `ir == prev` (capped at 8 iterations), and Phase 2 runs once.
- **Idempotence**: `TempRegisterReusePass` assigns colors in first-appearance order (`__tmp0`, `__tmp1`, ...), so re-running `IROptimizerPipeline().optimize(...)` on already-optimized IR yields `ir_twice == ir_once`.

---

## 3. Pass Details & Semantic Guarantees

### C1 — Fallthrough Jump Elimination (`FallthroughJumpEliminationPass`)

- Scans strictly forward from each `IRJump(cond="always", target=L)` across consecutive `IRLabel` nodes until the next non-label instruction (or EOF).
- If `IRLabel(name=L)` appears in that label-only gap, `Emitter` assigns `L` the exact next instruction address, so the jump is eliminated.
- **Preserved**: All conditional jumps (`cond != "always"`), all `IRLabel` nodes (including labels referenced by `IRSet(to="__ret_...", from_=lbl)`), loop back-edges, and non-fallthrough jumps.

### C2 — Safe Jump Threading (`JumpThreadingPass`)

- Maps every `IRLabel` to the first non-label instruction at or after it (`first_exec_idx`).
- Resolves chains `L1 -> L2 -> ... -> C` only through `IRJump(cond="always")` nodes with zero intervening non-label instructions.
- Updates unconditional `IRJump` targets first, then conditional `IRJump` targets.
- **Safety boundaries**:
  - Never threads *through* conditional jumps, `IRRaw`, `IRSet`, `IROp`, or `__fn_*` function entry labels.
  - Detects cycles via a visited set and returns the original target when encountering a pure jump cycle, preventing infinite loops and oscillation.
  - Preserves all `IRLabel` definitions so `IRSet(from_=lbl)` return targets remain valid.

### C3 — Self-Copy & Single-Use Temporary Propagation

- **Self-Copy Elimination**: Deletes `IRSet(to=x, from_=x)` only when `x.isidentifier()`, `not x.startswith("@")`, `x not in ("true", "false", "null")`, and `x not in label_names`.
- **Single-Use Temporary Propagation** (restricted to `__tmpN` with globally 1 definition and `<= 1` use, inside a single basic block defined by referenced labels/jumps/terminators/barriers):
  1. *Dead pure temporary*: Deletes `IRSet` (not targeting `@...`) or `IROp` (`op != "rand"`, not targeting `@...`) when `use_count == 0`. Never deletes `op rand` or `IRRaw`.
  2. *Forward copy propagation*: `IRSet(to=__tmpK, from_=val)` -> substitutes `val` into the single consumer `j` in the same block when `val` is neither a label nor an `@` register (`@time`, `@tick`, `@unit`, `@counter`), no intervening instruction modifies `val` or acts as a barrier, and the target slot is a safe operand role.
  3. *Direct-destination folding*: `producer(dest=__tmpK)` (`IROp` or single-destination known `IRRaw` such as `read`, `sensor`, `select`, `getlink`) + `IRSet(to=x, from_=__tmpK)` -> rewrites producer destination to `x` and removes `IRSet`, provided `x` is a safe mutable identifier (not `@...`, not `__ret_*`, not a label) and is neither read nor written between `i` and `j`.

---

## 4. CFG & Liveness Model (C4)

### Control Flow Graph (`build_ir_cfg`)

Partitions instructions into `IRBasicBlock` nodes using standard leader rules (entry `0`, every `IRLabel`, and instructions immediately following `IRJump`, `IRSet(to="@counter")`, `stop`, or `end`). Directed edges model:

- Sequential fallthrough (`B -> B_next`)
- Unconditional and conditional `IRJump` targets
- Function return edges: `IRSet(to="@counter", from_="__ret_<fn>")` connects to all return-site `IRLabel` blocks stored via `IRSet(to="__ret_<fn>", from_=ret_lbl)`
- `stop` (`succs = []`) and `end` (edge back to entry block `0`)

### Backward Liveness & Interference (`analyze_liveness`)

1. Computes upward-exposed `use_set` and `def_set` per basic block restricted to `__tmpN` registers.
2. Iterates standard dataflow equations to fixed point:
   - `live_out[B] = union(live_in[S] for S in succs[B])`
   - `live_in[B] = use_set[B] | (live_out[B] - def_set[B])`
3. Sweeps backward within each basic block starting from `live = set(live_out[B])`:
   - Every defined `__tmpN` interferes with all `__tmpN` in `live` (except itself when dead immediately after the instruction, because Mindustry reads operands before writing destinations).
   - Multi-output instructions (`unpackcolor`, `ulocate`, `ucontrol getBlock`) additionally add pairwise interference among all defined outputs and between defined outputs and read inputs.
   - Any `__tmpN` in `live_in[entry_block]` or live across/referenced by an opaque barrier (`unknown IRRaw` or `sync`) is **pinned** and excluded from renaming, with its color index reserved.

### Register Reuse Safety (`TempRegisterReusePass`)

- Never renames user variables, `@` special registers, `__ret_<fn>`, or `__retval_<fn>`.
- Preserves loop-carried temporaries (e.g., `BlockArray.fill()` index registers and dynamic `range()` stop/step registers) via loop back-edges in the CFG.
- Preserves temporaries live across user function calls via conservative call/return CFG edges.
- Uses greedy graph coloring ordered by first appearance, reserving pinned register indices.

---

## 5. Unsupported Cases, Limitations & Future Opportunities

### Conservatively Untouched Cases

- Programs with explicit numeric `jump(addr, ...)` instructions or non-protocol `@counter` reads/writes.
- Programs with opaque/unknown `IRRaw` opcodes (temporaries live across or referenced by unknown raw instructions are pinned).
- Context-insensitive return edges: if function `f` is called from two sites where site 1 holds `__tmpA` live across the call and site 2 holds `__tmpB` live across the call, both `__tmpA` and `__tmpB` propagate conservatively through `f`.
- Dead code after terminators inside an unreferenced basic block is left to Milestone B's CFG pruning (`compiler.py`) or preserved verbatim per ADR-003.

### Regression Coverage

- [`tests/test_ir_optimizer.py`](../../../tests/test_ir_optimizer.py): Unit tests covering C1, C2, C3, C4 (CFG, liveness, interference, barriers, reuse), pipeline idempotence, CLI `-O`, recursion rejection, and decompiler roundtrips.
- [`tests/test_milestone_c_jvm.py`](../../../tests/test_milestone_c_jvm.py): Mindustry `v160.7` JVM differential tests across C1–C4, decompiler roundtrips, and all 23 compilable `examples/compiler/*.py` files.

### Next Optimization Opportunities

1. **Milestone D (Host Compilation Speed)**: Implement Proposal 6 from `COMPILER_PERFORMANCE_AUDIT.md` (`ASTValidator` `frozenset` type lookup, deduplicated module scans, and direct IR validation).
2. **Context-Sensitive Interprocedural Liveness**: Cloned or call-site-scoped liveness summaries for functions called from multiple sites with distinct live temporaries.
3. **Copy Coalescing Across Adjacent Basic Blocks**: Safe cross-block dead-temp/copy folding when dominance and single-predecessor invariants are proven.
