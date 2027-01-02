# mlog-py Development Roadmap (`v0.13.0` → `v1.0.0`)

- **Baseline Release**: `v0.13.0` (Mindustry v8 `v160.9`, `53/53` opcodes, `2,432/2,432` verified tests; M1–M8 shipped)
- **Last Updated**: 2027-01-02
- **Planning Structure**: Three-tier roadmap — completed execution log for **`v0.13.0`**, milestone-level execution plan for **`v0.14.0` (`M1`–`M8`)**, and strategic milestone framing for **`v0.15.0` → `v1.0.0`**.

---

## 1. Guiding Principles & Non-Negotiable Invariants

Every milestone in this roadmap adheres strictly to these project invariants:

1. **Zero Runtime Dependencies**: The published `mlog-py` package (`requires-python = ">=3.11"`) remains 100% pure Python stdlib at runtime.
2. **Zero Breaking Changes (`v0.13.x` – `v0.16.x`)**:
   - `compile_py()` preserves existing signatures and defaults (`optimize=False`, `allow_functions=False`).
   - All new optimizer passes and CLI/analysis behaviors are opt-in or strictly additive.
   - `mlog.beta` remains a backward-compatible alias after promotion.
   - Any breaking API cleanup is deferred until `v1.0.0` with an accompanying ADR.
3. **Hardware-Honest Mindustry Semantics**: Abstractions map cleanly to Mindustry's flat register and `double[]` memory-block architecture without hidden instruction explosions or silent data loss.
4. **Zero-Guessing Decompiler & SSOT Metadata**: `mlog/metadata.py` and `mlog/mlog_registry.py` remain the single source of truth; unproven decompiler reconstructions fall back to `UnstructuredNode`.
5. **Automated `mlog/` ↔ `src/` Mirror Parity**: Keep `src/` byte-identical via `tools/sync_src_mirror.py` + CI verification until `v1.0.0` evaluates retiring or thinning `src/` via a dedicated ADR.
6. **Evidence-Based Verification**: Every milestone passes `tools/sync_src_mirror.py --check`, `ruff check .`, `isort --check-only .`, `mypy mlog` + hand-maintained `.pyi` stubs (`mlog/arrays.pyi`, `mlog/beta/__init__.pyi`, `mlog/decompiler/__init__.pyi`), `python run_tests.py --fast` (`0` skips), and `python run_tests.py --jvm` (`0` skips on real Mindustry `v160.9` JVM). Architectural or semantic changes require an ADR in `docs/adr/`.

---

## 2. `v0.13.0` (Shipped) — Engineering Foundation, In-Game Typed Arrays & Ecosystem

`v0.13.0` followed a balanced three-beat structure: pay down the core engineering backlog first, deliver hardware-honest in-game typed arrays and lightweight zero-overhead DSL ergonomics, and ship high-leverage Mindustry CLI/ecosystem tooling.

### Beat 1 — Core Engineering Foundation

#### M1: Mirror Sync Automation & PEP 604 Typing Modernization (`8effb14`)
- Added `tools/sync_src_mirror.py` (`--check` / `--write`) and wired it into `.github/workflows/ci.yml`.
- Removed deferred ignores `UP007` and `UP045` from `pyproject.toml`, modernizing legacy `Union[X, Y]` / `Optional[X]` annotations to PEP 604 (`X | Y`, `X | None`).

#### M2: Modularize Remaining High-LOC Modules (`0f566ab`)
- Split `mlog/content_dataflow.py` (`7,873` → `620` LOC facade + 6 internal modules) and `mlog/decompiler/structurer.py` (`1,882` → `272` LOC facade + 2 internal modules) with 100% public import compatibility and byte-identical MLOG output across all 20 benchmarks and 32 corpus files.

#### M3: Package-Wide `mypy` Cleanup & CI Typing Gate (`79401c3`)
- Resolved all static typing errors across `mlog/` and hand-maintained `.pyi` stubs and enabled mandatory `mypy` gating in `.github/workflows/ci.yml`.

### Beat 2 — In-Game Typed Arrays, `mlog.beta` Promotion & Lightweight DSL

#### M4: Hardware-Honest In-Game Typed Arrays & `mlog.beta` Stabilization (`31560da`, ADR-007)
- Authored [ADR-007](adr/0007-hardware-honest-in-game-typed-arrays.md), promoted `LocalArray`, `BlockArray`, unified `Array`, and 10 first-class in-game type tokens (`Item`, `Liquid`, `Block`, `UnitType`, `StatusEffect`, `Team`, `Weather`, `Building`, `Unit`, `Color`) to top-level `mlog`, keeping `mlog.beta` as an exact alias.
- Enforced hardware-honest `BlockArray` semantics (`logic_id` encode/decode for `Item`/`Liquid`/`Block`/`UnitType`, direct IEEE-754 double storage for `int`/`float`/`bool`/`Color`, compile-time rejection of `Unit`/`Building`/`str`/`StatusEffect`/`Team`/`Weather`).

#### M5: Lightweight Zero-Overhead DSL Ergonomics (`8ddf11b`)
- Added compile-time `IntFlag` (`auto()`), constant tuples (`ConstTable` with unrolled loops & indexing), `abs()` + verified `math.*` built-ins, and `-D KEY=VAL` / `--define` flags with dead-branch pruning and `static_assert`.

### Beat 3 — Mindustry Ecosystem & Developer Experience

#### M6: Unified `mlog check` Command (`9b6f286`)
- Added `mlog/checker.py` and `mlog check <path>` combining compilation validation, `.mlog` validation, content validation, and processor budgets (`1,000` instructions, `500` jumps, `64-byte` UTF-8 link names) with `--strict`, `--cache`, and `--format text|json|sarif` (SARIF 2.1.0).

#### M7: `mlog run` — Real JVM Execution & Debug CLI (`edfd4d8`)
- Added `mlog/runner.py` and `mlog run <file.py|file.mlog>` executing on the real Mindustry `v160.9` JVM harness with `--ticks`, `--ipt`, `--watch-vars`, `--dump-vars`, `textBuffer`/`draw` inspection, `--format json`, and actionable JVM setup guidance.

#### M8: Pure-Python `.msch` & Base64 Schematic Exporter (`4b29448`)
- Added zero-dependency `mlog/schematic.py` (`SchematicBuilder`, link inference, multi-tile layout), `mlog schematic`, and `mlog compile --msch`, verified round-trip against real Mindustry `Schematics.read()` & `Schematics.place()` in the `v160.9` JVM harness.

---

## 3. `v0.14.0` — Decompiler P0/P1 Hardening, Core Ergonomics, Next-Gen `-O` & JVM Fuzzer

`v0.14.0` focuses on closing all P0/P1 decompiler and round-trip correctness gaps, delivering high-leverage low-risk compiler ergonomics, upgrading the opt-in `-O` optimizer, and establishing a JVM differential fuzzing safety net before adding multi-file bundling and composite 0-heap structures in `v0.15.0`.

### Beat 1 — Diagnostics, SSOT Parity & Decompiler P0/P1 Hardening

#### M1: Compiler Diagnostics, CLI Quick Wins & SSOT Registry/Resolver Parity
- **Deliverables**:
  - **Actionable Built-in Error Hints**: map unsupported Python built-ins (`int`, `round`, `pow`, `float`, `bool`, `str`) in `mlog/parser.py` to hardware-honest mlog alternatives (`math.floor` / `op("floor", ...)` / `x // 1`, `a ** b`, etc.) before `difflib` fuzzy matching so `int(x)` never suggests `print`; fix tuple-unpacking error text to include `ucontrol.get_block`.
  - **CI-Safe Clipboard Behavior**: skip auto-copy in `mlog compile` when `CI=true` or `GITHUB_ACTIONS=true` unless `--clipboard` is explicitly passed (preserving interactive default; note `mlog schematic` is already opt-in).
  - **SSOT Registry & Content Resolver Parity**: update `extract_liquids()` in `mlog/extract_registry.py` to include `CellLiquid` (`@neoplasm`, fixing `content_aware=True` crashes) and regenerate registry/stubs; add `message.mission` to `MESSAGE_METHODS` in `mlog/_compiler_namespaces.py`; eliminate unused legacy `Items`/`Liquids`/`Units` imports under `content_aware=True`; sync `mlog/decompiler/content_resolver.py` (`localeprint`, `draw.image`, `effect`, `setrule` in `allowed_content_types_for_call_arg`, and fix `weathersense` `arg_idx == 0` `dest` bug); import `REG_ALIGN` SSOT in `mlog/decompiler/dsl_symbols.py`.
- **Acceptance Criteria**:
  - Unit tests verifying built-in hint diagnostics, `CI`-guarded clipboard behavior, `@neoplasm` content-aware round-trip, `message.mission`, `content_resolver.py`, and clean `content_aware=True` imports.
  - Full `ruff`, `isort`, `mypy`, mirror parity, `--fast`, and `--jvm` checks pass with `0` skips.

#### M2: Shared Two-Pass Vanilla Symbolic Label Support (P0)
- **Deliverables**:
  - Extract a single shared two-pass Mindustry symbolic label resolver (`label:` occupying `0` instruction slots, `jump <label> ...`, duplicate/undefined label diagnostics, accurate source line numbers) and wire it across `mlog/decompiler/parser.py`, `mlog/validator.py`, `mlog/checker.py`, and `mlog/_content_dataflow_mlog.py`.
- **Acceptance Criteria**:
  - Unit + JVM `v160.9` tests verifying symbolic labels across `decompile()`, `validate_mlog()`, `mlog check`, and `mlog run`, including duplicate/undefined label errors and exact `1,000`-instruction budget accounting (`0` slots per label).

#### M3: Indirect `@counter` Terminators & `FunctionAnalyzer` ABI/CFG Hardening (P0, ADR-008)
- **Deliverables**:
  - Author **ADR-008** specifying indirect `@counter` CFG terminator semantics, round-trip address-shift safety, and hardened subroutine ABI recovery.
  - Treat `@counter` writes (`set @counter ...`, `op ... @counter ...`) as non-fallthrough indirect terminators in `MlogInstruction` (`mlog/decompiler/instruction.py`) and `CFGBuilder` (`mlog/decompiler/cfg.py`); harden `_ir_range_always_terminates()` (`mlog/compiler.py`) for `IROp`/`IRRaw` `@counter` writes and `while True:` latch-elision safety; extend `_has_unsafe_address_shift` guards in `mlog/decompiler/_structurer_regions.py`.
  - Harden `mlog/decompiler/function_analyzer.py`: recognize Mindustry's relative-counter subroutine call idiom (`op add <ret> @counter <offset>; jump <fn> always 0 0` paired with `set @counter <ret>`), bound backward parameter absorption to the current CFG basic block (preventing merge-point hoisting out of `if` branches), remove the hardcoded 10-instruction lookback limit (`> 9` parameters), stop promoting write-only globals into parameters, recover direct-to-param `op` / nested call arguments (`f(a + 1)`, `f(g(a))`), and handle `-O`-propagated `__retval_<fn>` return captures without leaking internal registers.
- **Acceptance Criteria**:
  - Pure-Python + JVM `v160.9` regression tests covering indirect `@counter` dispatch/returns, relative-counter calls, `> 9` parameters, branch-local parameter absorption, write-only globals, nested calls, and `-O` function round-trips with `0` regressions.

#### M4: Semantic Argument, Bare `@`-Token, Python 3.11 Fidelity & Round-Trip Corpus
- **Deliverables**:
  - Extend ADR-004's `raw("@...")` contract to all `is_ident=False` intrinsic value slots (`print`, `localeprint`, `write`, `draw`, `ucontrol`, `setrate`, `unpackcolor`, `setprop`, `effect`, `playmusic`, `setrule`, `playsound`, etc. — preserving `v0.13.0` `ConstTable` content tokens).
  - Scope `_PARAM_ROLE_MAP` in `mlog/decompiler/semantics.py` by opcode (`ubind`, `status`, `weathersense`, `weatherset`, `spawn`, `explosion`, `getflag`, `setflag`, `ucontrol build`).
  - Guard `draw.print` alignment detection against `defined_variables`, preserve runtime variable operands in `playsound` and `clientdata` (`mlog/_compiler_intrinsics.py`), fix `select` truthiness on `""`, and ensure `FormattedStringExpr` (`mlog/decompiler/expression.py`) emits strictly Python 3.11-compatible f-strings (no PEP 701 nested quotes/backslashes).
  - Add pure-Python + JVM `v160.9` round-trip regression suites for `v0.13.0` M4/M5 features (`LocalArray`, `BlockArray[T]`, `IntFlag`, `ConstTable`, `math.*`, `-D`), `allow_functions=True` + `optimize=True`, and real-world 750–950-instruction programs (symbolic labels, `@counter` subroutines, non-canonical `draw clear`/`stroke` padding, tight `1,000`-instruction budgets); evaluate idiomatic `abs(x)` recovery, `raw("@...")` purity in `select`, and non-canonical padding preservation.
- **Acceptance Criteria**:
  - All new M4/M5, `-O`, Python 3.11 f-string, and large-program round-trip tests pass on Python `3.11`–`3.14` and real Mindustry `v160.9` JVM with `0` skips.

---

### Beat 2 — Lightweight Compiler Ergonomics

#### M5: Zero-Overhead Scalar Constants, Plain Tuple Unpacking & Function Scoping Safety
- **Deliverables**:
  - **Module-Level `typing.Final` Scalar Constants**: support `BANK_BASE: Final = 262` (and `Final[int]`/`Final[float]`/`Final[bool]`/`Final[str]`) folded at compile time with `0` runtime `set` instructions and `-D` override compatibility.
  - **Plain Parallel Tuple Assignment / Unpacking**: support `a, b, c = 1, 2, 3`, simultaneous swaps `a, b = b, a` (with temp protection), and `a, b = CONST_TUPLE` alongside existing `ulocate`/`unpackcolor`/`ucontrol.get_block` unpacking.
  - **Function Scoping Safety & Documentation**: add static caller/callee register-collision diagnostics along the call graph (and evaluate opt-in local register mangling / explicit `global` declarations), plus document flat-register scoping and no-tuple-return limits clearly in `docs/compiler.md`.
- **Acceptance Criteria**:
  - Unit + JVM `v160.9` equivalence tests verifying `Final` zero-instruction folding, `-D` override, parallel swap safety, `ConstTable` unpacking, and call-graph register-collision warnings/errors.

---

### Beat 3 — Next-Gen `-O` Optimizer & JVM Differential Fuzzer

#### M6: Modularize `mlog/optimizer.py` into `mlog/optimizer/`
- **Deliverables**:
  - Split `mlog/optimizer.py` (`2,392` LOC) into a cohesive `mlog/optimizer/` package (pipeline & safety guards, liveness & bitset analysis, register coloring, peephole/CFG passes) while preserving 100% public import compatibility (`from mlog.optimizer import ...`) and syncing `src/optimizer/` via `tools/sync_src_mirror.py`.
- **Acceptance Criteria**:
  - Zero behavior change; `100%` byte-identical MLOG output across all benchmarks and corpus files; full `--fast` and `--jvm` suites pass with `0` skips.

#### M7: Next-Gen `-O` Optimizer Passes (`optimize=True`, ADR-009)
- **Deliverables**:
  - Author **ADR-009** specifying soundness invariants, side-effect barriers, and `@counter`/layout safety rules for new opt-in `-O` passes (keeping `optimize=False` as the default).
  - Add CFG-wide Dead Store / Dead Code Elimination (DCE), Copy & Constant Propagation (including immutable module-level scalar constants), Branch Folding, Local Common Subexpression Elimination (CSE), Small / Single-Site Function Inlining, unused `__retval_<fn>` elimination, and redundant call-argument copy elision.
  - Track instruction/jump savings across both micro-benchmarks and large `def`-heavy real-world programs in `tools/benchmark_compiler.py`.
- **Acceptance Criteria**:
  - Measurable instruction and jump reductions on `tools/benchmark_compiler.py` with `100%` behavioral equivalence verified on real Mindustry `v160.9` JVM (`eval(unoptimized) == eval(optimized)`).

#### M8: JVM Differential Fuzzing Harness
- **Deliverables**:
  - Add an automated property-based AST/CFG differential fuzzer (`tools/fuzz_differential.py` + deterministic seeded smoke test in the JVM suite) verifying `eval(unoptimized) == eval(optimized)` and `eval(mlog) == eval(compile(decompile(mlog)))` on the real Mindustry `v160.9` JVM engine.
- **Acceptance Criteria**:
  - Deterministic seeded differential fuzzing runs cleanly in `--jvm` with zero semantic mismatches and produces minimal reproducible bug reports on failure.

---

## 4. Strategic Framing (`v0.15.0` → `v1.0.0`)

### `v0.15.0` — Static Multi-File Bundler, Advanced 0-Heap Data Structures & `mlog.std`
- **Static Module Bundler (ADR-010)**: compile-time `from helper import fn` across local project `.py` files with deterministic name mangling (`__mod_fn`), automatic dead-function stripping, source-location preservation across files, and compile-time rejection of circular/dynamic imports.
- **Advanced 0-Heap Data Structures & DSL**:
  - **Compile-Time `Struct` / `@dataclass` (ADR-011)**: flattened scalar registers for local instances (`p_x`, `p_y`) and strided `BlockArray[Struct]` memory layout (`base + i * stride + field_offset`) enabling type-safe Shared Memory IPC.
  - **`BitSet` / `BitArray`**: compact bit-packed boolean arrays (`32–48` flags per slot) over registers or memory blocks.
  - **Iteration & Control Flow**: `for x in arr` / `enumerate(arr)` (unrolled on `LocalArray`, indexed loop on `BlockArray`), hardware link iteration sugar `for b in links(blocks.duo)` (lowered to `getlink` + `sensor @type`), `def` default & keyword arguments, `@inline`, and `match`/`case` (dense integer jump table via `op add @counter`; sparse `if`/`elif` dispatch; preserving ADR-005's static-index rule for `LocalArray`).
- **`mlog.std` Pure-DSL Standard Library**: composable `RingBuffer`, `Stack`, `Queue`, `clamp`, `lerp` built cleanly atop Bundler + `@inline` + `Struct`/`BlockArray` without bloating compiler internals.

### `v0.16.0` — Next-Gen Decompiler, Modularization Wave 2 & Multi-Processor Ecosystem
- **Next-Gen Decompiler (Zero-Guessing Preserved)**:
  - **Partial / Regional CFG Structuring**: isolate irreducible backward-jump SCCs into local `UnstructuredNode` regions while structuring surrounding reducible `if`/`while` regions (replacing the all-or-nothing whole-program bailout in `CFGStructurer.structure()` while strictly preserving raw jump target addresses).
  - Provable `for i in range(...)` loop recovery.
  - Jump-table / state-machine dispatch recognition (paired with `v0.15.0`'s `match`/`case` jump tables) with strict `UnstructuredNode` fallback whenever equivalence is unproven.
  - Expanded World Processor `v160.9` round-trip test corpus.
- **Modularization Wave 2**:
  - Split `.pyi` stub generation out of `mlog/metadata.py` (`4,805` LOC).
  - Split JSON and SQLite storage backends out of `mlog/content_cache.py` (`3,024` LOC).
  - Extract CLI entry points and subcommand handlers into `mlog/cli.py` out of `mlog/__init__.py` (`2,050` LOC) before adding new subcommands (`mlog test`, `mlog init`).
  - Monitor remaining >2,000-LOC modules (`mlog/compiler.py` `3,451`, `mlog/_compiler_intrinsics.py` `2,443`, `mlog/_content_dataflow_project.py` `2,113`) for targeted decomposition as features grow.
- **Multi-Processor & Developer Workflow Tooling**:
  - Multi-processor `.msch` schematics sharing memory banks via a formal **Memory Bank Header Protocol (ADR-012)** built on `SchematicBuilder`.
  - User script testing framework (`mlog.testing` / `mlog test`) for asserting registers, memory cells, `textBuffer`, and `control` actions against the JVM harness.
  - `mlog init` project scaffolder (multi-file template, VS Code/Pylance stub configuration, `mlog check`/`mlog run` starter setup).
  - Published Docs Site + Cookbook (MkDocs / GitHub Pages).
  - Begin staged migration of the `75` legacy `src.*`-importing test files toward `mlog.*` in preparation for `v1.0.0`.
- **Companion Ecosystem Track (Decoupled from Core Releases)**:
  - LSP / VS Code extension developed on an independent companion track so TypeScript/VSCE tooling never blocks core pure-Python `mlog-py` releases.

### `v1.0.0` — Public API Stability & Strict SemVer
- Freeze and certify public API contracts (`mlog.*`, `mlog.content.*`, `mlog.decompiler.*`, CLI subcommands, flags, and exit codes) under strict Semantic Versioning, including evaluating cleanup of `62+` legacy non-unit weapon/part tokens in `mlog_registry_data.UNITS` via `extract_units()`.
- Evaluate unifying CLI clipboard defaults via a dedicated ADR (opt-in `--clipboard` across `compile` and `schematic`, plus optional `--clipboard` for `decompile`, or TTY-only without `-o`).
- Evaluate and execute `src/` mirror retirement or thin compatibility shim via a dedicated ADR (completing migration of `src.*`-importing tests).
- Certify Python `3.15` support once upstream toolchain and build backends stabilize, while maintaining automated weekly Mindustry upstream tracking (`.github/workflows/mindustry-upstream-latest.yml`).

---

## 5. Explicit Non-Goals

To protect instruction-budget predictability, maintainability, and zero-dependency guarantees, `mlog-py` intentionally excludes:

- **Dynamic heap collections** (`list`, `dict`, `set`, unbounded dynamic strings) — incompatible with Mindustry's flat register / fixed memory-block hardware.
- **Full Python OOP & closures** (class inheritance, dynamic dispatch, exceptions `try`/`except`, runtime closures) — incompatible with Mindustry's lack of heap and call stack.
- **Custom pure-Python Mindustry VM emulator** — `mlog run` and `mlog test` execute on the real Mindustry JVM engine to guarantee zero semantic drift.
- **Browser / Pyodide Web Playground** — out of scope for the core `v0.13.0`–`v1.0.0` roadmap.
