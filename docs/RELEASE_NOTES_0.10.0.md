# mlog-py 0.10.0 Release Notes

- **Version**: `0.10.0`
- **Previous Published Release**: `v0.9.0` (`0596c23`, `2026-11-08`, live on GitHub Releases and PyPI)
- **Date**: `2026-12-24`
- **Target Engine**: Mindustry v8 (`v160.7`)
- **Python Compatibility**: `requires-python = ">=3.9"` (runtime-tested on Python `3.9`–`3.14` in GitHub Actions CI run [`51562694627`](https://github.com/annguyen2k8/mlog-py/actions/runs/51562694627); local Termux runtime verification used Python `3.14.10`)
- **Runtime Dependencies**: None (pure Python standard library)

> [!NOTE]
> `v0.9.0` (`0596c23`) was already tagged, released on GitHub, and published to PyPI on `2026-11-08`. Milestone W established that all changes after `0596c23` (commits `c4e05c3`–`beacb58`, unpushed Milestones L–Q, and uncommitted Milestones R–X) require a new minor release: **`0.10.0`** (annotated tag `v0.10.0`). These notes replace the misnumbered draft `docs/RELEASE_NOTES_0.9.0.md`.

---

## Highlights

`mlog-py 0.10.0` expands the package from a compiler/decompiler into a compiler, decompiler, and static Mindustry content intelligence toolkit targeting Mindustry v8 (`v160.7`), while hardening compiler/optimizer semantic equivalence, decompiler round-trip fidelity, and execution performance:

1. **Typed Static Content API (`mlog.content`)** and DSL compiler integration.
2. **Optional Content-Aware Decompilation** (`content_aware=True` / `--content-aware`).
3. **Static Content Dependency Analysis, Validation & Explainability** (`analyze_content`, `analyze_project`, `validate_content`, `validate_project`, Provenance DAG, CLI `analyze` / `validate`).
4. **Incremental Persistent Caching** (hardened `json` default + opt-in `sqlite` WAL backend, SHA-256 integrity, cross-process locking, lazy provenance reconstruction).
5. **Opt-In Dataflow & Interprocedural Analysis** (intra-module and cross-module call graphs, static import resolution, Tarjan SCC fixpoint handling, transitive cache invalidation).
6. **Opt-In Conservative IR Optimizer Pipeline** (`IROptimizerPipeline` via `optimize=True` / `-O` / `--optimize`, leaving `optimize=False` as the default) plus differential equivalence verification against Mindustry v160.7.
7. **Compiler, Decompiler & Harness Hardening + Speedups** (Milestones A–U, including `35.2×` JVM test harness speedup and `20/20` benchmark workload gains).

---

## New Public APIs & Intended Use

All new public APIs are re-exported from top-level `mlog` (`mlog.__all__` now contains `150` symbols from `MLOG_EXPORTS`, including `beta` and `content`) and typed in the bundled `.pyi` stubs.

### 1. Mindustry v160.7 Static Content API (`mlog.content`)

- **Purpose**: Typed, offline lookup of Mindustry v160.7 content definitions and relationships (`items`, `liquids`, `blocks`, `units`, `status_effects`, `sectors`, `planets`, `weathers`, `teams`, `unit_commands`, `unit_stances`) separate from runtime game objects.
- **Key Exports**: `ContentDatabase`, `ContentCollection`, `BlockCollection`, `UnitCollection`, `ContentDef` subclasses (`ItemDef`, `LiquidDef`, `BlockDef`, `UnitDef`, `StatusEffectDef`, `SectorDef`, `PlanetDef`, `WeatherDef`, `TeamDef`, `UnitCommandDef`, `UnitStanceDef`), `ItemStack`, `ContentType`, `BlockCategory`, `UnitCategory`, `UnknownContentError`, and relationship helpers (`requirements_for`, `blocks_using_item`, `status_for_liquid`, `liquids_causing_status`, `status_for_weather`, `status_opposites`, `status_affinities`, `sectors_on_planet`, `planet_of_sector`, `tech_parent`, `tech_children`, `by_token`, `by_logic_id`, `search`, `get`, `require`).
- **DSL Integration**: Content objects pass directly into `sensor`, `ubind`, `ucontrol`, `ulocate`, `setblock`, `spawn`, `status`, `fetch`, `query`, `weathersense`, `weatherset`, `control.config`, and `lookup` (via `.logic_id`) with static category validation.
- **Example**: `examples/content_discovery.py`, `examples/compiler/content_aware_dsl.py`.

### 2. Optional Content-Aware Decompilation

- **Signatures**:
  - `decompile(mlog_text, filename='<stdin>', *, debug=False, return_source_map=False, content_aware=False)`
  - `decompile_with_source_map(mlog_text, filename='<stdin>', *, debug=False, content_aware=False)`
  - CLI: `mlog decompile --content-aware`
- **Intended Use**: Emit unambiguous `mlog.content` references (e.g., `content.items.copper`, `content.units.ground.dagger`) instead of raw strings. Default `content_aware=False` preserves prior output; unknown, ambiguous, quoted string literals, or `content`-shadowed scopes stay conservative.
- **Example**: `examples/decompiler/content_aware_decompile.py`.

### 3. Content Dependency Analysis & Static Validation

- **Signatures & Defaults**:
  - `analyze_content(source, *, mode='auto', filename='<stdin>', dataflow=False, options=None, interprocedural=False) -> ContentDependencyReport`
  - `analyze_project(target, *, recursive=True, exclude_dirs=None, extensions=('.py', '.mlog'), dataflow=False, options=None, cache=None, interprocedural=False) -> ProjectContentReport`
  - `validate_content(source, *, mode='auto', filename='<stdin>', dataflow=False, options=None, interprocedural=False) -> ContentValidationReport`
  - `validate_project(target, *, recursive=True, exclude_dirs=None, extensions=('.py', '.mlog'), dataflow=False, options=None, cache=None, interprocedural=False) -> ProjectValidationReport`
  - `AnalysisOptions(dataflow=False, explain=False, interprocedural=False)`
- **Types**: `ContentDependency`, `ContentDependencyReport`, `ProjectContentDependency`, `ProjectContentReport`, `ProjectDependencyGraph`, `UnknownContentReference`, `SkippedFile`, `ContentDiagnostic`, `DiagnosticSeverity`, `ContentValidationReport`, `ProjectValidationReport`, `ContentInferenceRecord`, `ContentReferenceLocation`.
- **Diagnostic Codes**:
  - `error`: `MLOG-C001` (category mismatch), `MLOG-C002` (unknown collection / invalid `lookup` category), `MLOG-C003` (unknown member), `MLOG-C004` (ambiguous `@token`), `MLOG-C005` (unreadable/unparseable file; `info` for unsupported extension).
  - `warning`: `MLOG-C010` (unknown/modded `@token`), `MLOG-C011` (`ucontrol.build` on non-buildable/environment/privileged block), `MLOG-C012` (opposite status effects in same file), `MLOG-C013` (single-file mixed-planet), `MLOG-C015` (project-wide mixed-planet), `MLOG-C016` (ambiguous branch value with incompatible candidate).
  - `info`: `MLOG-C020`–`MLOG-C025` (reactive affinities, liquid/weather status co-references, construction requirements, tech-tree co-references, privileged World Processor block reference, compatible ambiguous branch values).
- **CLI Subcommands**: `mlog analyze` and `mlog validate` with `--format {markdown,json}`, `-o/--output`, `--no-recursive`, `--dataflow`, `--explain`, `--interprocedural`, `--cache`, `--no-cache`, `--clear-cache`, `--cache-dir`, `--cache-backend {json,sqlite}`, `--cache-stats` (`analyze` adds `--fail-on-unknown`; `validate` adds `--severity`, `--code`, `--fail-on {none,error,warning,info}`). Exit codes: `0` success, `1` I/O/parse/CLI error, `2` failure threshold met, `130` `KeyboardInterrupt`.

### 4. Analysis Provenance & Explainability

- **Signatures**:
  - `explain_inference(record: ContentInferenceRecord) -> InferenceExplanation`
  - `explain_diagnostic(diagnostic: ContentDiagnostic, report=None) -> DiagnosticExplanation`
  - `build_analysis_trace(report) -> AnalysisTrace`
- **Types**: `AnalysisTrace`, `InferenceExplanation`, `DiagnosticExplanation`, `ExplanationStep`, `ProvenanceKind`, `InferenceStatus`.
- **Intended Use**: Inspect why an inference resolved, remained unresolved, or became ambiguous, or trace which inference chains produced a validation diagnostic. Enabling `explain=True` (or `--explain`) automatically enables `dataflow=True`.
- **Note**: JSON/SQLite persistent caches store provenance in compact split encoding (`split-v1`) and reconstruct DAG objects lazily only when explanations are requested.

### 5. Incremental Caching & SQLite Backend

- **Signatures & Defaults**:
  - `CacheOptions(enabled=True, persist=False, cache_dir=None, max_entries=2048, max_disk_entries=4096, backend='json', lock_timeout=10.0)`
  - `AnalysisCache(options=None, *, persist=None, cache_dir=None, max_entries=None, max_disk_entries=None, backend=None, lock_timeout=None, registry_fingerprint_fn=None)`
  - `CacheStats`
- **Cache Safety & Keying**:
  - Default `cache=None` disables caching; passing `cache=True` enables an in-memory LRU (`persist=False`).
  - Cache keys hash `CACHE_SCHEMA_VERSION = 2`, `ANALYZER_CACHE_VERSION = "mlog-content-v1"`, `MINDUSTRY_VERSION`, `compute_registry_fingerprint()`, `kind`, normalized `file_key`, extension, mode, analysis flags, transitive dependency fingerprint (when cross-module interprocedural analysis is active), and UTF-8 content SHA-256.
  - Persistent entries use strict JSON schema validation + `payload_sha256` checksum (no `pickle`), per-directory thread locking, and OS file locking (`fcntl.flock` on POSIX, `msvcrt.locking` on Windows) with bounded `lock_timeout`. Corrupt or incompatible entries are safely ignored and recomputed.
- **Backends**:
  - `json` (default persistent backend): Portable, single-file-per-entry, `split-v1` lazy provenance, no `-wal`/`-shm` sidecars; preferred on network mounts.
  - `sqlite` (opt-in via `backend="sqlite"` or `--cache-backend sqlite`): SQLite WAL mode; preferred for concurrent multi-process writers or avoiding many small entry files.

### 6. Interprocedural & Cross-Module Analysis

- **Signatures & Defaults**:
  - `build_call_graph(source_or_tree) -> CallGraph`
  - `build_project_call_graph(files_by_rel, *, module_path_aliases=None) -> CallGraph`
  - `CallEdge`, `CallGraph`, `InterproceduralStats`
  - Activated via `interprocedural=True` / `AnalysisOptions(interprocedural=True)` / `--interprocedural` (automatically enables `dataflow=True`).
- **Behavior**:
  - Standalone `analyze_content()` / `validate_content()` perform **intra-module** analysis only.
  - `analyze_project()` / `validate_project()` additionally resolve static module, package (`__init__.py`), namespace, relative, conditional `if`, and static `__all__` wildcard imports **without executing user source code**.
  - Tarjan SCC fixpoint iteration is bounded at `_MAX_SCC_ITERATIONS = 8`; non-convergent SCCs widen soundly to `UNKNOWN_VAL`. Branch joins (`_SummaryBranchVal`) widen past `16` distinct candidates.
  - Dynamic constructs (`sys.path` mutations, `importlib.import_module()`, `__import__()`, wildcard imports without static `__all__`, `if TYPE_CHECKING:`, closures, `*args`/`**kwargs`) remain conservatively `InferenceStatus.UNRESOLVED`.
  - Transitive dependency fingerprints invalidate downstream callers/importers when an imported module changes, renames, or is deleted, without invalidating unrelated files.

---

## Optimizer Opt-In Behavior & Equivalence

- **Default Unchanged**: `compile_py(..., optimize=False)` remains the default and routes IR through `PassThroughOptimizer`.
- **Opt-In Activation**: Pass `compile_py(..., optimize=True)` or CLI `-O` / `--optimize` to run `IROptimizerPipeline` (`max_iterations=8`):
  1. `SelfCopyEliminationPass`
  2. `SingleUseTempPropagationPass`
  3. `SelfCopyEliminationPass`
  4. `JumpThreadingPass`
  5. `FallthroughJumpEliminationPass`
  6. `TempRegisterReusePass` (CFG-liveness register reuse)
- **Equivalence Hardening (Milestones R–S)**:
  - Fixed `_RAW_KEYWORD_INDICES` against Mindustry v160.7 `LStatements.java` for `ubind`, `spawn`, `radar` (`sortOrder`), `weatherset`, `weathersense`, `status` (`effect`), `setprop`, and `ulocate` (`flag`).
  - Marked raw `IRRaw` nodes carrying `set`, `op`, or `jump` as opaque barriers in `_classify_ir_raw()`.
  - Fixed `SingleUseTempPropagationPass` Rule 3 observable checkpoint ordering and cleared stale `def_sites[x]` entries on chained temp folds.
  - Verified against Mindustry v160.7 JVM engine via `tests/optimizer_diff_harness.py` and the 127-case curated + seeded corpus (`tests/optimizer_corpus.py`).
  - Custom `IRNode` subclasses are treated conservatively as layout-unsafe in `_check_safe_layout()`, and `Emitter` / `MlogValidator` retain cold-path `isinstance` fallbacks.

---

## Decompiler & Compiler Semantic Improvements

- **Post-Test Loop Rotation & Structuring (`7d2708c`, `0a7e914`)**: Rotated `for`/`while` loops to post-test form with matching decompiler recovery, improved function loop structuring, safe nested `continue` reconstruction, and return-expression simplification.
- **DSL Symbol Exports & SourceMap Alignment (Milestones G, H, I, L)**: Separated decompiler DSL symbols from `MLOG_EXPORTS` (`150` symbols; no spurious `from mlog import main`), aligned `SourceMapEmitter` imports with `content_aware`, fixed lexical scoping for module branches and comprehension walrus expressions, and scoped `is_content_shadowed()` per function/module (`SourceMap` schema `version="1.0"` unchanged).
- **Semantic Fidelity & Round-Trip Hardening (Milestones M, N, P)**: Precedence (`not`, chained comparisons, `**`), string unescaping, color/keyword/hyphen handling, float `emod` folding guards, `parse_mlog_int` / `parse_mlog_float` bounds, complex `pow` and 64-bit bitwise guards, `@counter` op preservation, `ulocate`/`message` fallbacks, loop `pre_instrs` overwrite safety, guarded rotated `for`-`else` exit detection, non-return `@counter` write protection, `_address_shift_positions` tracking, and preamble-gap fallbacks.
- **Execution Trace Verification (`ed7e17a`, Milestone N)**: Added `--trace` / daemon `TRACE` mode in `MindustryHarness.java`, `trace_with_mindustry()`, and `tests/execution_trace_harness.py`.

---

## Intentional Validation & Scoping Behavior Changes

These changes intentionally tighten validation, scoping, or internal layout compared to `v0.9.0`:

1. **Semicolon Rejection (Milestone P)**: Unquoted `;` statement separators in MLog input now raise explicit `MlogParseError` / `ValidationError` diagnostics instead of being silently mis-parsed.
2. **`select` Condition Validation (Milestone P)**: `select` condition operands are validated against `VALID_CONDITION_OPS`.
3. **Function Definition & Shadowing Rules (Milestone K)**:
   - Nested or conditional `def` statements are explicitly rejected (`CompileError`).
   - Calling a scalar function parameter by name (`p(...)` or `p.method(...)`) inside its own body is explicitly rejected.
   - Module-level `def <name>(...):` consistently shadows built-in DSL intrinsics (`raw`, `len`, `sensor`, `min`, etc.) across all call positions in that module.
4. **Scope-Aware `content_aware` Suppression (Milestone L)**: `is_content_shadowed()` is scoped per function/module with a conservative global-read guard so shadowing `content` inside one function suppresses `content_aware` emission only inside that body (matching between `FunctionDef.to_python()` and `SourceMapEmitter`).
5. **Slotted Compiler/Optimizer Dataclasses on Python 3.10+ (Milestones J, T, U)**: `SourceLocation`, `IRNode` subclasses, `IRBasicBlock`, `IRCFG`, and `LivenessResult` use `slots=True` on Python 3.10+ via `_SLOTS_KWARGS` (non-slotted fallback on Python 3.9). Ad-hoc attribute assignment on instances is rejected on Python 3.10+.
6. **IR Validation Path**: `compile_py()` now validates emitted IR and label tables via `MlogValidator.validate_ir(ir, label_table)` instead of re-parsing emitted mlog text.

---

## Performance Summary

- **Optimizer Pipeline**: Milestone K cut `IROptimizerPipeline` time by `-38.3%` to `-57.1%` (`large_branchy`: `32.121` → `13.787 ms`). Milestone T improved all `20 / 20` benchmark workloads further (`Opt`: `-3%` to `-28%`, `emit`: `-17%` to `-29%`, `validator`: `-46%` to `-65%`; large end-to-end workloads `-7%` to `-12%`).
- **Frontend & Lowering**: Direct type dispatch in `ASTValidator` / `_AST_DISPATCH` / `Compiler`, single-pass `SourceMap` emission, and slotted IR dataclasses reduce overhead and allocations.
- **Lazy Provenance & Caching**: `split-v1` compact encoding + lazy DAG reconstruction avoids allocating `ExplanationStep` objects until explanations are requested.
- **JVM Harness (`MindustryHarness.resetWorld()`)**: Fixing an `O(N^2)` `arc.Events` listener leak sped up `python3 run_tests.py --jvm` from `1197.88s` (`722` tests) to `33.98s` (`726` tests) — **`35.2×`** faster.

---

## Python Compatibility Verification Status

Python `3.9`–`3.14` runtime compatibility was verified in GitHub Actions CI run [`51562694627`](https://github.com/annguyen2k8/mlog-py/actions/runs/51562694627) (`6/6` jobs green on commit `d46df6c` using [`.github/workflows/ci.yml`](../.github/workflows/ci.yml)), where each job ran `python run_tests.py --fast` plus wheel and sdist clean-install smoke tests. Local Termux runtime verification used Python `3.14.10`.

| Python Version | Environment | Status | Evidence |
| --- | --- | :---: | --- |
| `3.9` (`3.9.25`) | GitHub Actions (`ubuntu-22.04`) | **Verified (CI)** | `1482` ran / `1472` passed / `10` skipped / `0` fail / `0` err (`38.92s`), `mypy 1.19.1`, `build 1.4.4`, wheel + sdist smoke `OK: 0.10.0 3.9.25` |
| `3.10` (`3.10.22`) | GitHub Actions (`ubuntu-latest`) | **Verified (CI)** | `1482` ran / `1472` passed / `10` skipped / `0` fail / `0` err (`29.98s`), `mypy 2.5.0`, `build 1.6.1`, wheel + sdist smoke `OK: 0.10.0 3.10.22` |
| `3.11` (`3.11.18`) | GitHub Actions (`ubuntu-latest`) | **Verified (CI)** | `1482` ran / `1472` passed / `10` skipped / `0` fail / `0` err (`30.45s`), `mypy 2.5.0`, `build 1.6.1`, wheel + sdist smoke `OK: 0.10.0 3.11.18` |
| `3.12` (`3.12.16`) | GitHub Actions (`ubuntu-latest`) | **Verified (CI)** | `1482` ran / `1472` passed / `10` skipped / `0` fail / `0` err (`33.65s`), `mypy 2.5.0`, `build 1.6.1`, wheel + sdist smoke `OK: 0.10.0 3.12.16` |
| `3.13` (`3.13.18`) | GitHub Actions (`ubuntu-latest`) | **Verified (CI)** | `1482` ran / `1472` passed / `10` skipped / `0` fail / `0` err (`33.31s`), `mypy 2.5.0`, `build 1.6.1`, wheel + sdist smoke `OK: 0.10.0 3.13.18` |
| `3.14` (`3.14.11`) | GitHub Actions (`ubuntu-latest`) | **Verified (CI)** | `1482` ran / `1472` passed / `10` skipped / `0` fail / `0` err (`34.21s`), `mypy 2.5.0`, `build 1.6.1`, wheel + sdist smoke `OK: 0.10.0 3.14.11` |
| `3.14` (`3.14.10`) | Local Linux `aarch64` (Termux) | **Verified (local)** | Pure-Python `--fast` (`1482/1482`, `0` skips), Mindustry v160.7 `--jvm` (`726/726`, `0` skips, `97.01s`, OpenJDK `21.0.13.1`), and wheel/sdist clean-install smoke tests |

CI total across 6 matrix jobs: `8892` ran / `8832` passed / `60` skipped / `0` failures / `0` errors. The `10` skipped tests per CI job are expected environmental skips: `9` tests requiring the sibling Mindustry v160.7 / JVM checkout (`test_block_array.py`: `2`, `test_local_array.py`: `1`, `test_unified_array.py`: `2`, `test_p5_remediation.py`: `2`, `test_int_enum.py`: `1`, `test_content_api.py`: `1`) and `1` test requiring optional `pyright` (`test_packaging_and_wheel.py`: `1`). The JVM tier (`run_tests.py --jvm`) runs locally against Mindustry v160.7 rather than inside the pure-Python CI workflow.

---

## Known Limitations & Migration Considerations

1. **Migration from `0.9.0`**:
   - Existing `compile_py(...)` and `decompile(...)` call sites keep compatible defaults (`optimize=False`, `content_aware=False`, `allow_functions=False`, `fold_constants=True`, `validate=True`).
   - Check MLog inputs for unquoted `;` separators or invalid `select` condition operators (now rejected explicitly).
   - Remove any nested/conditional `def` statements or parameter-name calls inside DSL functions.
   - If custom tooling sets ad-hoc attributes on `SourceLocation`, `IRNode`, `IRBasicBlock`, `IRCFG`, or `LivenessResult`, expect `AttributeError` on Python 3.10+ due to `slots=True`.
   - Note that `mlog.beta` remains explicitly beta/evolving alongside `Development Status :: 4 - Beta`.
2. **CI & Packaging Tools**:
   - [`.github/workflows/ci.yml`](../.github/workflows/ci.yml) is tracked on `main` and passed `6/6` jobs on GitHub Actions run [`51562694627`](https://github.com/annguyen2k8/mlog-py/actions/runs/51562694627) (pure-Python tier + wheel/sdist clean-install smoke); the JVM tier runs locally where the Mindustry v160.7 checkout is available. `twine` and `check-wheel-contents` are not installed in the local Termux environment (both run in `.github/workflows/publish.yml` during GitHub Release publication).
3. **Python 3.9 Stdlib Discovery Edge Cases (AD3)**:
   - Because Python `3.9` lacks `sys.stdlib_module_names`, static cross-module import classification falls back to filesystem metadata discovery (`_discover_stdlib_modules_from_filesystem()` in `mlog/content_dataflow.py`). This covers standard CPython layouts (`stdlib`, `platstdlib`, `lib-dynload/`, Windows `DLLs/`, and `sys.builtin_module_names`) and passed native Python `3.9.25` CI, but has minor edge cases: it does not discover frozen modules, zip-packaged stdlib archives (e.g., Windows embeddable `python39.zip`), or non-standard multiarch extension directories; it can include distro packages placed directly inside `stdlib` outside `site-packages`/`dist-packages`/`purelib`/`platlib` (e.g., `debpython`); it skips `stdlib/lib-dynload` when `stdlib == purelib`; and it degrades to `sys.builtin_module_names` if `stdlib`/`platstdlib` are missing or unreadable. Python `3.10+` uses `sys.stdlib_module_names` directly and is unaffected.
4. **Minor `mlog.beta.Array` Typing Stub Limitations (AD4)**:
   - To preserve exact `LocalArray[T]` / `BlockArray[T]` return-type inference under `mypy 1.19.1` on Python `3.9`, `mlog/beta/__init__.pyi` models `Array` as a factory (`Array: _ArrayFactory`) rather than a generic class type, so using `Array[int]` as a type annotation is rejected by type checkers (use `LocalArray[T]` or `BlockArray[T]` in annotations instead; runtime behavior is unchanged and no repository code uses `Array[T]` as an annotation).
   - Two minor pre-existing overload edge cases remain: `Array[float](size=2, block="cell1", default=1.0)` is accepted statically despite raising `ValueError` at runtime, and contextual `BlockArray[str] = Array("cell1", 10, int)` falls through the `dtype` overload to `BlockArray[Any]`.
5. **Sdist Tar/Gzip Mtime Reproducibility**:
   - While wheel contents are reproducible under `SOURCE_DATE_EPOCH`, `setuptools` sdist `.tar.gz` archives can vary in directory/egg-info/gzip mtimes across builds (`0` file-content diffs observed in Milestone W).
6. **Sdist Omissions**:
   - `MANIFEST.in` currently includes `mlog/py.typed`, `mlog/**/*.pyi`, `mlog.pyi`, and `src/mlog.pyi`; `CHANGELOG.md`, `docs/`, and `examples/` are not included in sdists.
7. **Pre-Existing Typing & Platform Boundaries**:
   - Pre-existing `mypy` narrowing diagnostics remain on `type(x) is ...` exact-type dispatch paths in `optimizer.py`, `emitter.py`, and `validator.py` (no runtime impact).
   - Mindustry v8 (`v160.7`) flat memory model, `is` → `strictEqual` semantics, World Processor privilege requirements for the 25 privileged opcodes, and conservative `UnstructuredNode` fallbacks remain unchanged.
   - Historical `docs/release-readiness-0.9.0.md`, `docs/MILESTONE_V_RELEASE_CANDIDATE.md`, and `docs/MILESTONE_W_FINAL_FREEZE.md` are retained as historical audit records and intentionally keep their original `0.9.0` references.
