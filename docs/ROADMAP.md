# mlog-py Development Roadmap (`v0.13.0` → `v1.0.0`)

- **Baseline Release**: `v0.13.0` (Mindustry v8 `v160.9`, `53/53` opcodes, `2,432/2,432` verified tests; M1–M8 shipped)
- **Last Updated**: 2027-01-02
- **Planning Structure**: Two-tier roadmap — completed execution log for **`v0.13.0`**, and strategic milestone framing for **`v0.14.0` → `v1.0.0`**.

---

## 1. Guiding Principles & Non-Negotiable Invariants

Every milestone in this roadmap adheres strictly to these project invariants:

1. **Zero Runtime Dependencies**: The published `mlog-py` package (`requires-python = ">=3.11"`) remains 100% pure Python stdlib at runtime.
2. **Zero Breaking Changes (`v0.13.x` – `v0.15.x`)**:
   - `compile_py()` preserves existing signatures and defaults (`optimize=False`, `allow_functions=False`).
   - All new optimizer passes and CLI/analysis behaviors are opt-in or strictly additive.
   - `mlog.beta` remains a backward-compatible alias after promotion.
   - Any breaking API cleanup is deferred until `v1.0.0` with an accompanying ADR.
3. **Hardware-Honest Mindustry Semantics**: Abstractions map cleanly to Mindustry's flat register and `double[]` memory-block architecture without hidden instruction explosions or silent data loss.
4. **Zero-Guessing Decompiler & SSOT Metadata**: `mlog/metadata.py` and `mlog/mlog_registry.py` remain the single source of truth; unproven decompiler reconstructions fall back to `UnstructuredNode`.
5. **Automated `mlog/` ↔ `src/` Mirror Parity**: Keep `src/` byte-identical via `tools/sync_src_mirror.py` + CI verification until `v1.0.0` evaluates retiring or thinning `src/` via a dedicated ADR.
6. **Evidence-Based Verification**: Every milestone passes `ruff check .`, `isort --check-only .`, `mypy mlog` (once gated in M3), `python run_tests.py --fast` (`0` skips), and `python run_tests.py --jvm` (`0` skips on real Mindustry `v160.9` JVM). Architectural or semantic changes require an ADR in `docs/adr/`.

---

## 2. `v0.13.0` (Shipped) — Engineering Foundation, In-Game Typed Arrays & Ecosystem

`v0.13.0` follows a balanced three-beat structure: pay down the core engineering backlog first, deliver hardware-honest in-game typed arrays and lightweight zero-overhead DSL ergonomics, and ship high-leverage Mindustry CLI/ecosystem tooling.

### Beat 1 — Core Engineering Foundation

#### M1: Mirror Sync Automation & PEP 604 Typing Modernization (Wave 2C)
*Scheduled first so every subsequent milestone benefits from automated `mlog/` → `src/` mirroring.*

- **Deliverables**:
  - Add `tools/sync_src_mirror.py` with `--check` mode for CI and `--write` mode for local synchronization.
  - Wire `python tools/sync_src_mirror.py --check` into `.github/workflows/ci.yml`.
  - Remove deferred ignores `UP007` (`224` sites) and `UP045` (`1,326` sites) from `pyproject.toml`, modernizing legacy `Union[X, Y]` / `Optional[X]` annotations across the codebase to PEP 604 (`X | Y`, `X | None`).
- **Acceptance Criteria**:
  - `tools/sync_src_mirror.py --check` exits `0`.
  - `ruff check .` and `isort --check-only .` pass with zero errors and no `UP007`/`UP045` suppression.
  - `100%` byte-identical MLOG output across all benchmarks and corpus files; `--fast` and `--jvm` pass with `0` skips.

#### M2: Modularize Remaining High-LOC Modules (Wave 2A.2+)
- **Deliverables**:
  - Split `mlog/content_dataflow.py` (`7,873` LOC) into cohesive internal modules by responsibility (abstract value lattice, intra-module flow engine, call graph & Tarjan SCC fixpoint, cross-module import/symbol resolution).
  - Split `mlog/decompiler/structurer.py` (`1,882` LOC) into focused internal helpers (dominance & loop discovery, structured region builders for `if`/`elif`/`else`/`while`, unstructured fallback emitter).
  - Preserve 100% public import compatibility via top-level re-exports and sync mirrors via `tools/sync_src_mirror.py`.
- **Acceptance Criteria**:
  - Zero behavior change; `100%` byte-identical MLOG hashes on all 20 benchmarks + 32 corpus files.
  - Full `--fast` and `--jvm` test suites pass with `0` skips.

#### M3: Package-Wide `mypy` Cleanup & CI Typing Gate (Wave 2B)
- **Deliverables**:
  - Resolve all static typing errors across `mlog/` (and hand-maintained `.pyi` stubs).
  - Add a mandatory `mypy mlog` gate to the `lint` job in `.github/workflows/ci.yml` (verified on CI Linux Python 3.13).
- **Acceptance Criteria**:
  - `mypy mlog` passes with `0` errors in CI.
  - All isolated stub tests and full `--fast`/`--jvm` suites pass.

---

### Beat 2 — In-Game Typed Arrays, `mlog.beta` Promotion & Lightweight DSL

#### M4: Hardware-Honest In-Game Typed Arrays & `mlog.beta` Stabilization (ADR-007)
- **Deliverables**:
  - Author **ADR-007** (amending [ADR-005](adr/0005-p9-p12-hybrid-array-architecture.md)) documenting stable hybrid array promotion and hardware-honest in-game element typing.
  - Promote `LocalArray` and `BlockArray` directly into the top-level `mlog` namespace.
  - Upgrade `mlog.Array` into a 100% backward-compatible unified factory (`Array("cell1", 10)` → `BlockArray`, `Array(4)` → `LocalArray`, `Array[T](...)`); preserve `mlog.beta` as a compatibility alias.
  - Define first-class in-game type tokens usable both as generic subscripts (`Array[Item](4)`) and string `dtype` (`dtype="item"`), backed by regenerated `.pyi` stubs and compile-time type validation:
    - **Static Content Types** (aligned with `mlog.content`): `Item`, `Liquid`, `Block`, `UnitType`, `StatusEffect`, `Team`, `Weather`.
    - **Runtime Mindustry Types**: `Building`, `Unit`, `Color` (64-bit packed RGBA double), alongside `int`, `float`, `bool`, `str`, `Any`.
  - **Hardware-Honest Backend Semantics**:
    - `LocalArray[T]` (processor registers): natively stores all in-game types with zero runtime overhead and compile-time assignment/default type checking (e.g., assigning `units.dagger` to `LocalArray[Item]` raises `CompileError`).
    - `BlockArray[T]` (Memory Cell / Memory Bank `double[]`):
      - Stores `int`, `float`, `bool`, and `Color` directly as 64-bit IEEE-754 doubles (`read`/`write`).
      - Automatically encodes/decodes `logic_id`-backed content types (`Item`, `Liquid`, `Block`, `UnitType`) using 0-based native `logic_id` (`write <const_id>` for static literals, `sensor __tmp val @id` + `write` for runtime variables, `read` + `lookup <cat>` on reads) to stay interoperable with vanilla Mindustry memory-bank protocols.
      - Rejects non-storable live object references (`Unit`, `Building`, `str`) at compile time with an actionable diagnostic recommending `LocalArray` instead of silently writing `0.0`.
- **Acceptance Criteria**:
  - Real JVM `v160.9` runtime tests verifying every supported in-game type on `LocalArray` and round-trip ID/color persistence on `BlockArray`.
  - Regression tests covering legacy `from mlog import Array` compatibility, `mlog.beta` alias parity, compile-time type mismatch diagnostics, and `mypy` stub verification.

#### M5: Lightweight Zero-Overhead DSL Ergonomics
- **Deliverables**:
  - **`IntFlag` (`from enum import IntFlag`)**: compile-time bitmask flags supporting bitwise composition (`|`, `&`, `~`, `^`) and `auto()` powers of two, constant-folded with zero runtime overhead.
  - **Compile-Time Constant `tuple` (`ConstTable`)**: read-only module/local constant tuples (e.g., `ORES = (items.copper, items.lead, items.titanium)`) supporting unrolled `for ore in ORES:` loops and constant-folded indexing `ORES[k]` with zero register initialization cost.
  - **Python Math Built-ins**: lower built-in `abs(x)` and a verified `math.*` subset (`floor`, `ceil`, `sqrt`, `sin`, `cos`, `atan2`, `hypot`, `log`, `log10`) directly to native Mindustry `op` instructions (`op abs`, `op floor`, `op len`, `op angle`, etc.).
  - **Compile-Time Flags (`-D KEY=VAL` / `--define`) & `static_assert(cond, msg)`**: inject compile-time constants into constant folding and dead-branch pruning (`if DEBUG: ...` stripped cleanly with `0` runtime instructions) plus zero-cost compile-time invariant checks.
- **Acceptance Criteria**:
  - Unit + JVM `v160.9` equivalence tests verifying bitmask ops, unrolled constant tuples, math built-ins (including Mindustry degree/radian conventions documented clearly), `-D` pruning, and `static_assert` failure diagnostics.

---

### Beat 3 — Mindustry Ecosystem & Developer Experience

#### M6: Unified `mlog check` Command
- **Deliverables**:
  - Add `mlog check <path>` combining compilation validation, `validate_content` / `validate_project`, and Mindustry processor resource budgets (`1,000` instructions, `500` jumps, `64-byte` UTF-8 link names).
  - Support `--strict`, `--cache`, and `--format text|json|sarif` (SARIF 2.1.0 for GitHub Code Scanning & CI annotations) with documented exit codes.
- **Acceptance Criteria**:
  - Unit tests verifying text, JSON, and SARIF 2.1.0 outputs, cache reuse, threshold exit codes, and multi-file directory checks.

#### M7: `mlog run` — Real JVM Execution & Debug CLI
- **Deliverables**:
  - Add `mlog run <file.py|file.mlog>` powered by the existing real Mindustry JVM harness (`tools/harness` + `mindustry_discovery.py`) for 100% authentic game semantics.
  - Support `--ticks`, `--ipt`, `--watch-vars`, `--dump-vars`, `textBuffer` / `draw` command output, and machine-readable `--format json` execution traces.
  - Provide actionable setup instructions when Java or Mindustry artifacts are not configured locally.
- **Acceptance Criteria**:
  - End-to-end JVM tests covering both `.py` and `.mlog` inputs, tick limits, variable inspection, and graceful error reporting when JVM discovery fails.

#### M8: Pure-Python `.msch` & Base64 Schematic Exporter
- **Deliverables**:
  - Add `mlog/schematic.py` implemented purely with Python stdlib (`zlib`, `struct`, `base64` — zero external dependencies) to encode/decode Mindustry `.msch` binary files and clipboard-ready Base64 schematic strings.
  - Support single-processor schematics (`micro-processor`, `logic-processor`, `hyper-processor`, `world-processor`) with automatic tile layout of linked blocks inferred from the compiled program (`cell1`, `bank1`, `message1`, `display1`, `switch1`, etc.).
  - Expose CLI (`mlog schematic` / `mlog compile --msch`) and a composable Python `SchematicBuilder` API (ready for multi-processor extension in `v0.15.0`).
- **Acceptance Criteria**:
  - Round-trip verification against real Mindustry `Schematics.read()` inside the `v160.9` JVM harness confirming valid tile coordinates, relative processor links, and embedded `.mlog` source.

---

## 3. Strategic Framing (`v0.14.0` → `v1.0.0`)

### `v0.14.0` — Multi-File Compiler, Advanced 0-Heap Structures, Decompiler Sync & Next-Gen `-O` Optimizer
- **Decompiler Correctness, Symbolic Labels & Compiler ↔ Decompiler Synchronization (P0/P1)**:
  - **Indirect `@counter` Terminator & Round-Trip Address-Shift Fix (P0)**: treat `@counter` writes (`set @counter ...`, `op ... @counter ...`) as non-fallthrough indirect terminators in `MlogInstruction` and `CFGBuilder` so subroutine returns never fall through into adjacent call sites or get misclassified as `while True:` loops whose latch jump is elided by `_ir_range_always_terminates`; extend `_has_unsafe_address_shift` guards accordingly.
  - **Vanilla Symbolic Label Support (P0)**: add shared two-pass Mindustry label resolution (`label:` definitions occupying 0 instruction slots, `jump <label> ...`, duplicate/undefined label diagnostics) across `mlog/decompiler/parser.py`, `mlog/validator.py`, and `mlog/checker.py`.
  - **Function ABI & CFG Recovery Hardening**: recognize Mindustry's relative-counter subroutine call idiom (`op add <ret> @counter <offset>; jump <fn> always 0 0` paired with `set @counter <ret>`), bound `FunctionAnalyzer` backward parameter absorption to the current CFG basic block (preventing merge-point hoisting out of `if` branches), remove the hardcoded 10-instruction lookback limit (`> 9` parameters), stop promoting write-only globals into parameters, recover direct-to-param `op` / nested call arguments (`f(a + 1)`, `f(g(a))`), and handle `-O`-propagated `__retval_<fn>` return captures without leaking internal registers.
  - **Semantic Argument, Bare `@`-Token & Python 3.11 Fidelity**: extend ADR-004's `raw("@...")` contract to all `is_ident=False` intrinsic value slots (`print`, `localeprint`, `write`, `draw`, `ucontrol`, `setrate`, `unpackcolor`, `setprop`, `effect`, `playmusic`, `setrule`, `playsound`, etc. — preserving `v0.13.0` `ConstTable` content tokens), scope `_PARAM_ROLE_MAP` by opcode (`ubind`, `status`, `weathersense`, `weatherset`, `spawn`, `explosion`, `getflag`, `setflag`, `ucontrol build`), guard `draw.print` alignment detection against `defined_variables`, preserve runtime variable operands in `playsound`/`clientdata`, fix `select` truthiness on `""`, and ensure `FormattedStringExpr` emits strictly Python 3.11-compatible f-strings (no PEP 701 nested quotes/backslashes).
  - **SSOT Registry & Content Resolver Parity**: update `extract_liquids()` in `mlog/extract_registry.py` to include `CellLiquid` (`@neoplasm`, fixing `content_aware=True` crashes), add `message.mission` to compiler namespace method sets, eliminate unused legacy `Items`/`Liquids`/`Units` imports under `content_aware=True`, and sync `content_resolver.py` (`localeprint`, `draw.image`, `effect`, `setrule`, `weathersense`) and `dsl_symbols.py` (`REG_ALIGN` SSOT + IR-level symbol checks).
  - **Large-Program Round-Trip Corpus & Idiomatic Sync**: add pure-Python + JVM `v160.9` round-trip regression tests for `v0.13.0` M4/M5 features (`LocalArray`, `BlockArray[T]`, `IntFlag`, `ConstTable`, `math.*`, `-D`), `allow_functions=True` + `optimize=True`, and real-world 750–950-instruction programs (symbolic labels, `@counter` subroutines, non-canonical `draw clear`/`stroke` padding, tight 1,000-instruction budgets); evaluate idiomatic `abs(x)` recovery, `raw("@...")` purity in `select`, and non-canonical padding preservation.
- **Static Module Bundler**: compile-time `from helper import fn` across local project `.py` files with deterministic name mangling (`__mod_fn`), automatic dead-function stripping, and compile-time rejection of circular/dynamic imports.
- **Advanced 0-Heap Data Structures & DSL**:
  - **Compile-Time `Struct` / `@dataclass`**: flattened scalar registers for local instances (`p_x`, `p_y`) and strided `BlockArray[Struct]` memory layout (`base + i * stride + field_offset`) enabling type-safe Shared Memory IPC.
  - **`BitSet` / `BitArray`**: compact bit-packed boolean arrays (`32–48` flags per slot) over registers or memory blocks.
  - **Zero-Overhead Scalar Constants & Plain Tuple Unpacking**: support module-level `typing.Final` scalar constants (`BANK_BASE: Final = 262`, 0 runtime `set` instructions, `-D` override-compatible) and plain parallel tuple assignment/unpacking (`a, b, c = 1, 2, 3`, `a, b = b, a`, `a, b = CONST_TUPLE`) alongside existing `ulocate`/`unpackcolor`/`ucontrol.get_block` unpacking.
  - **Function Scoping Safety & Documentation**: add static caller/callee register-collision diagnostics along the call graph (and evaluate opt-in local register mangling / explicit `global` declarations), plus document flat-register scoping and no-tuple-return limits clearly in `docs/compiler.md`.
  - **Iteration & Control Flow**: `for x in arr` / `enumerate(arr)` (unrolled on `LocalArray`, indexed loop on `BlockArray`), hardware link iteration sugar `for b in links(blocks.duo)` (lowered to `getlink` + `sensor @type`), `def` default & keyword arguments, `@inline`, and `match`/`case` (dense integer jump table via `op add @counter`; sparse `if`/`elif` dispatch; preserving ADR-005's static-index rule for `LocalArray`).
  - **`mlog.std` Pure-DSL Standard Library**: composable `RingBuffer`, `Stack`, `Queue`, `clamp`, `lerp` built cleanly atop Bundler + `@inline` + `Struct`/`BlockArray` without bloating compiler internals.
- **Compiler Diagnostics & CLI Ergonomics**:
  - **Actionable Built-in Error Hints**: map unsupported Python built-ins (`int`, `round`, `pow`, `float`, `bool`, `str`) to hardware-honest mlog alternatives (`math.floor` / `op("floor", ...)` / `x // 1`, `a ** b`, etc.) before falling back to `difflib` fuzzy matching so `int(x)` never suggests `print`.
  - **CI-Safe Clipboard Behavior**: skip auto-copy in `CI` environments (`CI=true`, `GITHUB_ACTIONS=true`) unless `--clipboard` is explicitly passed (preserving interactive default until `v1.0.0` evaluates unifying `--clipboard` as opt-in across all subcommands).
- **Next-Gen `-O` Optimizer (`optimize=True`)**:
  - Modularize `mlog/optimizer.py` into `mlog/optimizer/` package.
  - Add CFG-wide Dead Store / Dead Code Elimination (DCE), Copy & Constant Propagation (including immutable module-level scalar constants), Branch Folding, Local Common Subexpression Elimination (CSE), Small / Single-Site Function Inlining, unused `__retval_<fn>` elimination, and redundant call-argument copy elision.
  - Track instruction/jump savings across both micro-benchmarks and large `def`-heavy real-world programs in `tools/benchmark_compiler.py`.
- **JVM Differential Fuzzing Harness**:
  - Automated property-based AST/CFG fuzzer verifying `eval(unoptimized) == eval(optimized)` and `eval(mlog) == eval(compile(decompile(mlog)))` on the real Mindustry JVM engine.

### `v0.15.0` — Next-Gen Decompiler, Modularization Wave 2 & Multi-Processor Ecosystem
- **Next-Gen Decompiler (Zero-Guessing Preserved)**:
  - **Partial / Regional CFG Structuring**: isolate irreducible backward-jump SCCs into local `UnstructuredNode` regions while structuring surrounding reducible `if`/`while` regions (replacing the all-or-nothing whole-program bailout in `CFGStructurer.structure()` while strictly preserving raw jump target addresses).
  - Provable `for i in range(...)` loop recovery.
  - Jump-table / state-machine dispatch recognition with strict `UnstructuredNode` fallback whenever equivalence is unproven.
  - Expanded World Processor `v160.9` round-trip test corpus.
- **Modularization Wave 2**:
  - Split `.pyi` stub generation out of `mlog/metadata.py` (`4,705` LOC).
  - Split JSON and SQLite storage backends out of `mlog/content_cache.py` (`3,026` LOC).
- **Multi-Processor & Developer Workflow Tooling**:
  - Multi-processor `.msch` schematics sharing memory banks via the Memory Bank Header Protocol.
  - User script testing framework (`mlog.testing` / `mlog test`) for asserting registers, memory cells, `textBuffer`, and `control` actions against the JVM harness.
  - `mlog init` project scaffolder (multi-file template, VS Code/Pylance stub configuration, `mlog check`/`mlog run` starter setup).
  - LSP / VS Code extension foundation and published Docs Site + Cookbook (MkDocs / GitHub Pages).

### `v1.0.0` — Public API Stability & Strict SemVer
- Freeze and certify public API contracts (`mlog.*`, `mlog.content.*`, `mlog.decompiler.*`, CLI subcommands, flags, and exit codes) under strict Semantic Versioning, including evaluating cleanup of legacy non-unit weapon/part tokens in `mlog_registry_data.UNITS` via `extract_units()`.
- Evaluate unifying CLI clipboard defaults (opt-in `--clipboard` across `compile`, `schematic`, and `decompile`, or TTY-only without `-o`) via a dedicated ADR.
- Evaluate and execute `src/` mirror retirement or thin compatibility shim via a dedicated ADR.
- Certify Python `3.15` support once upstream toolchain and build backends stabilize, while maintaining automated weekly Mindustry upstream tracking (`.github/workflows/mindustry-upstream-latest.yml`).

---

## 4. Explicit Non-Goals

To protect instruction-budget predictability, maintainability, and zero-dependency guarantees, `mlog-py` intentionally excludes:

- **Dynamic heap collections** (`list`, `dict`, `set`, unbounded dynamic strings) — incompatible with Mindustry's flat register / fixed memory-block hardware.
- **Full Python OOP & closures** (class inheritance, dynamic dispatch, exceptions `try`/`except`, runtime closures) — incompatible with Mindustry's lack of heap and call stack.
- **Custom pure-Python Mindustry VM emulator** — `mlog run` and `mlog test` execute on the real Mindustry JVM engine to guarantee zero semantic drift.
- **Browser / Pyodide Web Playground** — out of scope for the core `v0.13.0`–`v1.0.0` roadmap.
