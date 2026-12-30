# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.13.0] - 2026-12-30

### Added
- **Hardware-Honest In-Game Typed Arrays & `mlog.beta` Promotion (`31560da`, ADR-007)**:
  - Promoted `LocalArray`, `BlockArray`, unified `Array`, and 10 first-class Mindustry element type tokens (`Item`, `Liquid`, `Block`, `UnitType`, `StatusEffect`, `Team`, `Weather`, `Building`, `Unit`, `Color`) to top-level `mlog` via `mlog/arrays.py` & `mlog/arrays.pyi`, while preserving `mlog.beta` as an exact backward-compatible alias.
  - `LocalArray[T]` natively stores all 15 supported scalar/in-game types in processor registers with compile-time assignment, `default`, and `.fill()` type checks.
  - `BlockArray[T]` stores `int`/`float`/`bool`/`Color`/`Any` directly as IEEE-754 doubles, automatically encodes/decodes `logic_id`-backed content types (`Item`, `Liquid`, `Block`, `UnitType`) via native 0-based `logic_id` (`write <id>` / `sensor @id` / `lookup`), and rejects non-storable live references (`Unit`, `Building`, `str`) at compile time with actionable diagnostics.
- **Lightweight Zero-Overhead DSL Ergonomics (`8ddf11b`)**:
  - **`IntFlag` (`from enum import IntFlag, auto`)**: compile-time bitmask flags with powers-of-two `auto()` and constant-folded bitwise composition (`|`, `&`, `~`, `^`), preserving native `op not` lowering for plain integer `~x`.
  - **Compile-Time Constant Tuples (`ConstTable`)**: read-only module/local tuples supporting `len(T)`, positive/negative constant indexing `T[k]`, zero-register-init unrolled `for x in T:` loops (including `break`/`continue`/`else`), and typed array integration.
  - **Python Math Built-ins**: built-in `abs(x)` and `math.*` subset (`floor`, `ceil`, `sqrt`, `sin`, `cos`, `atan2`, `hypot`, `log` 1/2-arg, `log10`, plus `pi`/`e`/`tau`) lowering directly to native Mindustry `op` instructions (with Mindustry degree trig conventions).
  - **Compile-Time Flags (`-D KEY=VAL` / `--define`) & `static_assert(cond[, msg])`**: added `defines` parameter to `compile_py()` / `Compiler`, top-level constant override with dead-branch pruning (`0` emitted instructions for disabled branches), and zero-cost compile-time invariant checks.
- **Unified `mlog check` Command (`9b6f286`)**:
  - Added `mlog/checker.py` (`check_source`, `check_project`, `CheckOptions`, `CheckDiagnostic`, `FileBudgetStats`, `CheckReport`) and `mlog check <path>` combining compilation validation (`MLOG-E001`), `.mlog` syntax validation (`MLOG-E002`), static content validation (`MLOG-C*`), and Mindustry processor budgets (`MLOG-B001` `1,000` instructions, `MLOG-B002` `500` jumps, `MLOG-B003` `64-byte` UTF-8 link names).
  - Supports `--strict`, persistent `--cache` (`check_compile_cache.json` + `AnalysisCache`), `--format text|json|sarif` (SARIF 2.1.0 for GitHub Code Scanning), `-O`, `-D`, `--dataflow`, `--interprocedural`, and documented exit codes (`0`/`1`/`2`).
- **`mlog run` — Real JVM Execution & Debug CLI (`edfd4d8`)**:
  - Added `mlog/runner.py` (`run_source`, `run_file`, `RunOptions`, `WatchEvent`, `ExecutionReport`, `format_jvm_setup_instructions`) and `mlog run <file.py|file.mlog>` backed by the real Mindustry `v160.9` JVM harness (`MindustryHarness.java` `RUN_EX` & `DisplayCmd` draw decoding).
  - Supports `--ticks`, `--max-steps`, `--ipt`, `--processor`, `--watch-vars`, `--dump-vars`, `--all-vars`, `--trace`, `textBuffer`/`messages`/`memory`/`draw` command inspection, `--format text|json`, and actionable setup guidance when Java/Mindustry artifacts are unavailable.
- **Pure-Python `.msch` & Base64 Schematic Exporter (`4b29448`)**:
  - Added zero-dependency `mlog/schematic.py` (`zlib`, `struct`, `base64`, `json`) implementing Mindustry v8 `.msch` binary & Base64 encoding/decoding, `LogicBlock.compress()` config codec, automatic link inference (`infer_linked_blocks`), and composable `SchematicBuilder` with non-overlapping multi-tile 2D packing (matching `Block.sizeOffset = -((size - 1) // 2)`).
  - Added `mlog schematic` CLI subcommand (`--processor`, `--name`, `--description`, `--label`, `--no-links`, `--link-block`, `--base64`, `-o`) and `mlog compile --msch` (`--processor`, `--schematic-name`), verified end-to-end against real Mindustry `Schematics.read()` & `Schematics.place()` in the `v160.9` JVM harness.
- **Automated Mirror Sync & Package-Wide `mypy` CI Gate (`8effb14`, `79401c3`)**:
  - Added `tools/sync_src_mirror.py` (`--check` / `--write`) and wired both mirror parity verification and mandatory `mypy mlog` into `.github/workflows/ci.yml`.

### Changed
- **PEP 604 Typing Modernization (`8effb14`, `79401c3`)**:
  - Removed deferred `UP007` and `UP045` ignores from `pyproject.toml`, modernized `Union`/`Optional` annotations across the codebase to PEP 604 (`X | Y`, `X | None`), and resolved all static typing errors across `mlog/` and hand-maintained `.pyi` stubs (`mypy --python-version 3.13` & `3.11`).
- **Modularized High-LOC Analysis & Decompiler Modules (`0f566ab`)**:
  - Decomposed `mlog/content_dataflow.py` and `mlog/decompiler/structurer.py` into cohesive internal modules while preserving 100% public import compatibility and byte-identical MLOG output across all 20 benchmarks and 32 corpus programs.
- **Emitter Budget Opt-Out (`9b6f286`)**:
  - Added opt-in `enforce_limits: bool = True` to `Emitter.pass2_emit()` / `Emitter.emit()` (default unchanged) so `mlog check` reports exact resource counts even when limits are exceeded.

## [0.12.0] - 2026-12-29

### Added
- **Mindustry `v160.9` Baseline Promotion & Upstream Tracking (`c6d2b11`, ADR-006)**:
  - Promoted the default Mindustry baseline from `v160.7` to **`v160.9`** (`160c049424cf6f5e78b7876b3be70c1ae336b544`) via official content re-extraction (`python -m mlog.extract_content`), updating `mlog.content.MINDUSTRY_VERSION` to `'v160.9'` with zero content/logic-ID drift.
  - Promoted `.github/workflows/ci.yml` JVM CI job to `jvm-v160-9` (`archash=2f367c89060e89f743982012fba27c932736b050`, `lz4-java:1.12.0`) and added `.github/workflows/mindustry-upstream-latest.yml` for weekly/manual detection of newer `Anuken/Mindustry` releases.
  - Hardened `tests/test_milestone_al_jvm.py` to default to `v160.9` while auto-detecting local Mindustry checkout tags/SHAs cleanly.
- **`Vars.queries` (`@queries`) Built-In Variable (`264c8ee`)**:
  - Exported `Vars.queries` in `mlog_registry` and regenerated all 7 protected `.pyi` stubs via `python -m mlog.metadata` (`53/53` full typed opcodes, `37` built-in tokens).
- **Compile-Time Validation for `message()`, `cutscene()`, and World Processor Intrinsics (`264c8ee`)**:
  - Added strict compile-time validation with deterministic suggestions for Group A static-only tokens (`message`, `cutscene`, `effect`, `makemarker`, `marker.make`, `setmarker`) and Group B variable-capable tokens (`status`, `weathersense`, `weatherset`).
- **Opt-In Optimizer Improvements (`d920397`, `d1bab95`)**:
  - Upgraded `mlog/optimizer.py` with bitset liveness analysis, bitmask register palette coloring, and shared def-use caching (preserving `optimize=False` as the safe default).
  - Added `UnreachableCodeEliminationPass` (opt-in under `-O` / `optimize=True`) pruning unreachable instructions between unconditional terminators (`jump always`, `stop`, `end`, `set @counter`) and the next `IRLabel`.
- **Compiler Diagnostics, Ergonomics & CLI Developer Experience (`d09d6ab`, `d1bab95`)**:
  - Omitted dead trailing `set @counter __ret_<fn>` in `compile_function_def` when CFG reachability (`_ir_range_always_terminates`) proves every path terminates.
  - Added opt-in `CompileError.format_snippet(source, context_lines=1)` (preserving `str(CompileError)` unchanged).
  - Enabled keyword arguments for `message()` in `mlog/parser.py`, explicitly rejected `**kwargs` unpacking in intrinsics, and aligned `message()` `target_dest` assignment with `message.<method>()`.
  - Added CLI `compile` flags: `--stats` (instructions/1000, jumps/500, variables/temps, and `-O` savings), `--show-source` (rich caret error snippets), and stdlib-only `--watch` / `--watch-interval`.
  - Added non-fatal `check_link_name_warnings()` in `mlog/validator.py` warning when hardware link names exceed Mindustry `v160.9+`'s 64-byte UTF-8 LogicBlock binary limit.
- **CI Hygiene, Mirror Parity Gate & Packaging Hardening (`000b4f9`)**:
  - Added automated `tests/test_mirror_parity.py` (`mlog/` ↔ `src/` byte-parity + 7-stub verification) and `tools/verify_ci_fast_hygiene.py` enforcing zero Mindustry skips in `--fast`.
  - Excluded `src/` from source distributions (`MANIFEST.in`) and enabled `twine check --strict` + `check-wheel-contents` verification on pull requests in `.github/workflows/publish.yml`.

### Changed
- **Modularized Compiler Core (`6ef8b8a`)**:
  - Decomposed `mlog/compiler.py` (`7,784` → `2,971` LOC) into 4 cohesive internal modules (`_compiler_constfold.py`, `_compiler_arrays.py`, `_compiler_namespaces.py`, `_compiler_intrinsics.py`, mirrored in `src/` and forwarded via `src/__init__.py`) with 100% byte-identical MLOG output across all 20 benchmark workloads and 32 corpus programs.
- **Documentation Hygiene (`1618af4`)**:
  - Removed 62 historical point-in-time milestone/audit reports and duplicate `docs/HANDOFF.md` from `docs/` (preserved in Git history at tag `v0.11.0`), keeping `docs/` focused on live specifications, ADRs, and release notes.

### Fixed
- **Decompiler Round-Trip Edge Cases (`d920397`)**:
  - Deduplicated `is_python_keyword()`, prevented `__ret_<fn>_<N>` return-label collisions and recovered function-name shadowing (`raw`, `sensor`), enforced static keyword slot precedence, and preserved `UnstructuredNode` fallback on invalid `cutscene` forms.
- **Exception Narrowing (`264c8ee`)**:
  - Narrowed overly broad exception catches in `mlog/content_cache.py` and `mlog/content_analyzer.py` so unexpected programming errors propagate rather than being silently swallowed.
- **`mlog.beta.Array` Typing Stub Overloads (`d09d6ab`)**:
  - Tightened `mlog/beta/__init__.pyi` overloads so `Array[float](size=2, block="cell1", default=1.0)` and `BlockArray[str] = Array("cell1", 10, int)` are rejected statically by `mypy`.
- **JVM Harness Cleanliness (`000b4f9`)**:
  - Deduplicated final-state dump via `appendObservableCoreState()`, added deterministic `GlobalVars.rand` reset in `resetWorld()`, and eliminated `javac` `sun.misc.Unsafe` warnings in `tools/harness/MindustryHarness.java`.

## [0.11.0] - 2026-12-25

### Added
- **Native Chained Comparisons (`78c71b2`, Milestones B6 & B6.1)**:
  - Added full compiler support for arbitrary-length Python chained comparisons (`a < b < c`, `0 < Vars.time < 1e18`, `None is not x is not None`, etc.) in both value and condition contexts with left-to-right, at-most-once, short-circuit, mutation-safe evaluation and strict `is`/`is not` (`strictEqual`) semantics.
  - Snapshots intermediate volatile `@*` built-in registers and operands threatened by `ast.Call` mutations before their first comparison use, reusing the snapshot across adjacent links under both `optimize=False` and `optimize=True` (verified with unit, IR, and Mindustry `v160.7` JVM regression tests including `@counter` double-read protection).
  - Updated `tests/corpus/control_flow/short_circuit_ladder.py` to `(a < b < c)`, resolving the final repository-wide Ruff diagnostic (`PLR1716`).
- **Mindustry Baseline CI & Experimental v160.9 Workflow (`9adc855`, `ed475b8`, `f3218e0`, `a15ffb7`, ADR-006)**:
  - Added required `jvm-v160-7` CI job (Python `3.13`, JDK `21`, exact `archash=7445105cd2` and `lz4-java:1.10.2` verification) to `.github/workflows/ci.yml`.
  - Added isolated, non-blocking `.github/workflows/mindustry-v160-9.yml` workflow (`workflow_dispatch` and weekly Monday `06:00 UTC` schedule; never runs on push/PR) and `UnitAssembler` `@config` differential harness/discovery verification (`tests/test_harness_classpath.py`, `tests/test_milestone_al_jvm.py`).
- **Ruff & isort Policy and CI Integration (`9024c39`, Milestone AO5 & B10)**:
  - Configured `[tool.ruff]` and `[tool.isort]` in `pyproject.toml` with aligned `I001`/`isort` fixed point (`combine-as-imports = true`, `line-length = 88`, exact exclusion of the `7` generated `.pyi` stubs and `1` UTF-16 fixture while linting hand-maintained stubs).
  - Added `ruff>=0.17.6,<0.18` and `isort>=9.0.2,<10` to `requirements-dev.txt` and added a dedicated `lint` job running `ruff check .` and `isort --check-only .` in `.github/workflows/ci.yml`.

### Changed
- **Minimum Python Version Raised to 3.11 (`f72f094`, `3e09e67`, Milestone B9)**:
  - Updated `requires-python` from `>=3.9` to `>=3.11` in `pyproject.toml`, dropped Python `3.9` and `3.10` classifiers, and restricted officially supported and CI-verified classifiers/matrix to Python `3.11`–`3.14` (Python `3.15` is deferred/unsupported pending full toolchain and build-backend verification).
  - Updated Ruff `target-version` to `"py311"` and `isort` `py_version` to `311`; dropped obsolete `PYI034` and `FA100` ignores (keeping `UP007` and `UP045` deferred as a separate typing-style follow-up).
  - Removed proven-unnecessary Python `<3.11` runtime workarounds (`_SLOTS_KWARGS`, `hasattr(ast, "Match"|"TryStar"|"unparse")`, and filesystem stdlib discovery fallback in favor of native `sys.stdlib_module_names`), adopted `typing.Self` for `_CrossProcessLock.__enter__`, and migrated `typing.Callable` imports to `collections.abc.Callable` (Ruff `UP035`).
  - Updated compatibility tests and documentation (`tests/test_milestone_u_compat.py`, `tests/test_public_api_contracts.py`, `tests/test_cross_module_interprocedural.py`, `README.md`, `requirements-dev.txt`). Zero runtime dependencies, `optimize=False` default, `150`-symbol public API surface, and all `7` generated `.pyi` stubs remain unchanged.
- **Repository-Wide Lint, Safety & PEP 585 Typing Cleanup (`0e70f01`, `874d420`, Milestones B1–B5)**:
  - Reduced Ruff diagnostics from `5,598` (post-AO5 policy) to **`0`** (`B1`: `I001` `-170`; `B2`: unused/redef `-285`; `B3`: safety/exceptions `-273`; `B4.1`–`B4.4`: `-542` net incl. `RUF059` cleanup; `B5`: `UP006`/`UP035` `-4,327`; `B6`: `PLR1716` `-1`) and `isort --check-only .` failures from `141` to **`0`** across `mlog/`, `src/`, `tests/`, `tools/`, and `examples/` while preserving runtime behavior, mirror parity (`48/50`), and generated stubs (`7/7`).
- **Release Metadata & Version Bump (Milestone B10)**:
  - Bumped project version from `0.10.0` to `0.11.0` in `pyproject.toml`, `mlog/__init__.py`, `src/mlog.py`, and `tests/test_packaging_and_wheel.py`.
  - Added `docs/RELEASE_NOTES_0.11.0.md`, CI workflow badge in `README.md`, and Milestone B10 release-preparation report.

### Fixed
- **Live Generated Stub Test Mutation (`64c9eeb`, Milestone AO6)**:
  - Isolated `test_python_m_mlog_metadata_entrypoint` in `tests/test_imports_and_stub.py` to execute `python -m mlog.metadata` inside a unique `tempfile.TemporaryDirectory` with `PYTHONPATH=root_dir`, verifying all `7` generated `.pyi` stubs without overwriting live repository files.
- **Volatile Intermediate Operand Double-Read (`78c71b2`, Milestone B6.1 / B7-1)**:
  - Snapshotted volatile `@*` intermediate operands in `_compile_chained_compare_condition` before their first comparison use to preserve Python's once-only operand evaluation guarantee.
- **GitHub Actions Workflow Parse Error (`a15ffb7`)**:
  - Moved `${{ runner.temp }}` path variables from job-level `env:` to a `$GITHUB_ENV` setup step in `.github/workflows/ci.yml` and `.github/workflows/mindustry-v160-9.yml`.
- **Cross-Version Typing & AST Safety (`f72f094`, `de0be2d`)**:
  - Declared explicit narrowed type for `mod_sdata3: _LocalModuleStaticData` and guarded `if node.value is not None:` on `ast.DictComp.value` (sound on Python `3.11`–`3.14`; originally caught on Python `3.15.3` CI run `51765132433`) in `mlog/content_dataflow.py` / `src/content_dataflow.py`.

### Documentation
- Added `docs/adr/0006-mindustry-baseline-policy.md`, Milestone AK–AN reports, AO1–AO6 audits, B1–B9 reports, and `docs/RELEASE_NOTES_0.11.0.md`.

## [0.10.0] - 2026-12-24

### Added
- **Typed Mindustry v160.7 Static Content API (`mlog.content`, `c4e05c3`–`47d42c7`)**:
  - Added typed, static metadata namespaces (`items`, `liquids`, `blocks`, `units`, `status_effects`, `sectors`, `planets`, `weathers`, `teams`, `unit_commands`, `unit_stances`) and relationship queries (`requirements_for`, `blocks_using_item`, `status_for_liquid`, `liquids_causing_status`, `status_for_weather`, `status_opposites`, `status_affinities`, `sectors_on_planet`, `planet_of_sector`, `tech_parent`, `tech_children`, `by_token`, `by_logic_id`, `search`, `get`, `require`).
  - Integrated `mlog.content` definitions with DSL intrinsics (`sensor`, `ubind`, `ucontrol`, `ulocate`, `setblock`, `spawn`, `status`, `fetch`, `query`, `weathersense`, `weatherset`, `control.config`, and `lookup` via `.logic_id`) with static category validation in the compiler and `.pyi` stubs.
  - Audited and completed all `.pyi` typing stubs (`mlog.pyi`, `src/mlog.pyi`, `mlog/__init__.pyi`, `mlog/mlog_registry.pyi`, `mlog/beta/__init__.pyi`, `mlog/content/__init__.pyi`, `mlog/decompiler/__init__.pyi`) and updated `pyproject.toml` package-data to include `*/*.pyi`.
- **Optional Content-Aware Decompilation (`d92009f`)**:
  - Added opt-in `content_aware=False` parameter on `decompile()` / `decompile_with_source_map()` and CLI `--content-aware` flag to emit unambiguous `mlog.content` references while leaving unknown, ambiguous, quoted, or `content`-shadowed programs untouched.
- **Static Content Dependency Analysis, Validation & CLI Subcommands (`ecc967f`–`a1444ee`)**:
  - Added `analyze_content()`, `analyze_project()`, `ContentDependencyReport`, `ProjectContentReport`, `ProjectDependencyGraph`, and CLI subcommand `mlog analyze` (`--format {markdown,json}`, `--no-recursive`, `-o/--output`, `--fail-on-unknown`).
  - Added `validate_content()`, `validate_project()`, `ContentValidationReport`, `ProjectValidationReport`, `ContentDiagnostic`, `DiagnosticSeverity`, and CLI subcommand `mlog validate` (`--severity`, `--code`, `--fail-on {none,error,warning,info}`), covering diagnostic codes `MLOG-C001`–`MLOG-C005`, `MLOG-C010`–`MLOG-C013`, `MLOG-C015`–`MLOG-C016`, and `MLOG-C020`–`MLOG-C025`.
- **Flow-Sensitive Dataflow Analysis & Provenance Explainability (`e757c1d`–`b275b9b`)**:
  - Added opt-in `dataflow=False` / `AnalysisOptions(dataflow=...)` (`--dataflow`) for variable tracking, alias chains, lexical reassignment ordering, static literal collections, and deterministic lookups.
  - Added Analysis Provenance DAG and explainability API (`explain_inference`, `explain_diagnostic`, `build_analysis_trace`, `AnalysisTrace`, `InferenceExplanation`, `DiagnosticExplanation`, `ExplanationStep`, `ProvenanceKind`, `InferenceStatus`) and `--explain` CLI flag.
- **Incremental Project Analysis Caching & SQLite Backend (`0038f0c`–`a9323bb`)**:
  - Added `AnalysisCache`, `CacheOptions`, and `CacheStats` (`cache=None` default; `persist=False` in-memory LRU when `cache=True`), keyed by `CACHE_SCHEMA_VERSION = 2`, `ANALYZER_CACHE_VERSION = "mlog-content-v1"`, `MINDUSTRY_VERSION`, `compute_registry_fingerprint()`, analysis options, dependency fingerprint, and UTF-8 content SHA-256.
  - Added persistent `json` (default, `split-v1` compact encoding with lazy provenance DAG reconstruction) and opt-in `sqlite` (WAL) backends via CLI flags `--cache`, `--no-cache`, `--clear-cache`, `--cache-dir`, `--cache-backend {json,sqlite}`, and `--cache-stats`.
- **Intra-Module & Cross-Module Interprocedural Analysis (`4e4b592`–`502353d`)**:
  - Added opt-in `interprocedural=False` / `AnalysisOptions(interprocedural=...)` (`--interprocedural`), `build_call_graph()`, `build_project_call_graph()`, `CallEdge`, `CallGraph`, and `InterproceduralStats`.
  - Supported static module/package/`__init__.py`/namespace/relative imports, static `__all__` wildcard exports, conditional `if` imports, reusable function summaries, Tarjan SCC fixpoint handling (bounded at `_MAX_SCC_ITERATIONS = 8`), and dependency-aware transitive cache invalidation in `analyze_project()` / `validate_project()`.
- **Opt-In IR Optimizer Pipeline & Loop Rotation (`7d2708c`, `3fa950c`–`d3111f1`)**:
  - Implemented `IROptimizerPipeline` (`SelfCopyEliminationPass`, `SingleUseTempPropagationPass`, `JumpThreadingPass`, `FallthroughJumpEliminationPass`, and CFG-liveness `TempRegisterReusePass`), activated strictly via opt-in `compile_py(..., optimize=True)` or CLI `-O` / `--optimize`.
  - Added post-test loop rotation for `for`/`while` loops with matching decompiler recovery (`7d2708c`) and `BlockArray.fill()` / direct-target codegen improvements (`3fa950c`).
- **Verification, Benchmarking & CI Infrastructure (`1290051`, `e84c55a`, `ed7e17a`, Milestones R–V)**:
  - Added differential, metamorphic, lattice, and provenance test suites (`1290051`), JVM memory/halt observability and loop differential suites (`e84c55a`), and `TRACE` execution mode in `MindustryHarness.java` / `tests/execution_trace_harness.py` (`ed7e17a`).
  - Added optimizer differential equivalence harness (`tests/optimizer_diff_harness.py`), 127-case curated + seeded corpus (`tests/optimizer_corpus.py`), persistent 20-workload benchmark suite (`tools/benchmark_compiler.py`), compatibility regression suite (`tests/test_milestone_u_compat.py`), and GitHub Actions CI matrix (`.github/workflows/ci.yml`, `requirements-dev.txt`; tracked and green across Python `3.9`–`3.14` in run [`51562694627`](https://github.com/annguyen2k8/mlog-py/actions/runs/51562694627)).
  - Expanded documentation with Milestone A–X reports, `docs/release-readiness-0.9.0.md` (historical pre-freeze audit), and `docs/RELEASE_NOTES_0.10.0.md`.

### Changed
- **Release Metadata & Version Bump (Milestone X)**:
  - Bumped project version from `0.9.0` to `0.10.0` in `pyproject.toml`, `mlog/__init__.py`, `src/mlog.py`, and `tests/test_packaging_and_wheel.py` after Milestone W confirmed `v0.9.0` (`0596c23`, `2026-11-08`) is already published on GitHub Releases and PyPI.
  - Restored the original `[0.9.0] - 2026-11-08` changelog section verbatim and replaced the misnumbered draft `docs/RELEASE_NOTES_0.9.0.md` with `docs/RELEASE_NOTES_0.10.0.md`.
- **Intentional Validation & Scoping Tightening (Milestones K, L, P, U)**:
  - **Semicolon Rejection (Milestone P)**: Unquoted `;` statement separators now raise explicit `MlogParseError` / `ValidationError` diagnostics instead of being silently mis-parsed.
  - **`select` Condition Validation (Milestone P)**: `select` condition operands are validated against `VALID_CONDITION_OPS`.
  - **Module-Level Function & Parameter Shadowing Rules (Milestone K)**: Nested or conditional `def` statements are explicitly rejected; calling a parameter name as a function inside its own body is rejected; module-level `def <name>(...):` consistently shadows built-in intrinsics (`raw`, `len`, `sensor`, `min`, etc.) across all call sites.
  - **Scope-Aware `content_aware` Suppression (Milestone L)**: `is_content_shadowed()` is now scoped per function/module with a conservative global-read guard, disabling `content_aware` resolution only inside shadowed `FunctionDef` bodies in both `FunctionDef.to_python()` and `SourceMapEmitter` (`SourceMap` schema `version="1.0"` unchanged).
  - **Slotted Compiler/Optimizer Dataclasses on Python 3.10+ (Milestones J, T, U)**: `SourceLocation`, `IRNode` subclasses, `IRBasicBlock`, `IRCFG`, and `LivenessResult` use `slots=True` on Python 3.10+ via `_SLOTS_KWARGS` (non-slotted fallback on Python 3.9).
  - **Compiler Validation Path (`mlog/__init__.py`)**: `compile_py()` validates emitted IR/label tables via `MlogValidator.validate_ir(ir, label_table)` instead of re-parsing emitted mlog text.
  - **Opt-In Defaults Preserved**: `compile_py(..., optimize=False)`, `decompile(..., content_aware=False)`, and `analyze_*`/`validate_*` (`dataflow=False`, `interprocedural=False`, `explain=False`, `cache=None`) remain conservative opt-in defaults.
- **Decompiler Structuring & Control Flow (`0a7e914`, Milestones D–F)**:
  - Improved function loop structuring, shared CFG handling, safe nested `continue` reconstruction, and return-expression simplification.
- **Public API Export Cleanup (`beacb58`, Milestone G)**:
  - Separated decompiler DSL symbols from package API exports (`MLOG_EXPORTS`); `mlog.__all__` now exports `sorted(list(MLOG_EXPORTS))` (`150` symbols, keeping `beta` and `content`).

### Fixed
- **Static Analysis Soundness & Determinism (`1290051`, `502353d`)**:
  - Hardened cross-module import resolution, dependency-aware cache invalidation, branch-join widening (`_SummaryBranchVal` widens to `UNKNOWN_VAL` past 16 distinct candidates), non-convergent SCC widening (`_MAX_SCC_ITERATIONS = 8`), and provenance determinism.
- **DSL Symbol Export & SourceMap Correctness (`beacb58`, `459da04`, Milestones G–I, L)**:
  - Stopped user functions/variables like `main` from emitting spurious `from mlog import main` imports; aligned `SourceMapEmitter` import collection with `content_aware`; fixed lexical scoping for module branches and comprehension walrus expressions.
- **Intrinsic Dispatch & User-Function Resolution (`beacb58`, Milestone K)**:
  - Stopped `raw(...)` and `len(...)` fast paths from bypassing module-level user functions of the same name across expressions, assignments, statements, intrinsic args, and loop-rotation purity checks.
- **Decompiler Semantic Fidelity & Round-Trip Hardening (`c25e35b`, `0273996`, Milestones M, N, P)**:
  - Fixed operator precedence (`not`, chained comparisons, `**`), string unescaping, color/keyword/hyphen handling, float `emod` folding guards, numeric literal bounds (`parse_mlog_int` / `parse_mlog_float`), complex `pow` and 64-bit bitwise guards, `@counter` op preservation, `ulocate`/`message` fallbacks, loop `pre_instrs` overwrite safety, guarded rotated `for`-`else` exit detection, non-return `@counter` write protection, `_address_shift_positions` tracking, and preamble-gap fallbacks.
  - Fixed pre-existing P5 JVM/path, ADR-004 realworld, and decompiler example tests (`0273996`).
- **Optimizer Semantic Equivalence (Milestones R, S)**:
  - Fixed `_RAW_KEYWORD_INDICES` against Mindustry v160.7 `LStatements.java` for `ubind`, `spawn`, `radar` (`sortOrder`), `weatherset`, `weathersense`, `status` (`effect`), `setprop`, and `ulocate` (`flag`), eliminating confirmed dead-temp deletion and liveness-clobber miscompilations under `optimize=True`.
  - Marked raw `IRRaw` nodes carrying `set`, `op`, or `jump` as opaque barriers in `_classify_ir_raw()`.
  - Fixed `SingleUseTempPropagationPass` Rule 3 observable checkpoint ordering and cleared stale `def_sites[x]` entries on chained temp folds.
- **Custom `IRNode` Subclass Safety & Docstring Accuracy (Milestone U)**:
  - Restored cold-path `isinstance` fallbacks for custom `IRLabel`/`IRJump`/`IRSet` subclasses in `Emitter` and `MlogValidator`, and treated custom `IRNode` subclasses conservatively as layout-unsafe in `_check_safe_layout()`.
  - Updated stale `compile_py` docstring describing `optimize` as `"PassThrough in Phase 1"`.
- **Cross-Version Typing & Python 3.9 Compatibility (Milestones AC–AD, `cf7d7bf`, `fa51e1c`)**:
  - Replaced `hasattr(...)` dispatch in `build_analysis_trace()` (`mlog/content_explain.py`) with `isinstance(...)` narrowing to satisfy `mypy 2.5.0` union checks without `# type: ignore` suppressions.
  - Modeled `Array` in `mlog/beta/__init__.pyi` via `_ArrayFactory` / `_SpecializedArray` so `mypy 1.19.1` on Python `3.9` resolves `Array[T](...)` to `LocalArray[T]` / `BlockArray[T]` while preserving `default`/`dtype` inference.
  - Added filesystem stdlib module discovery fallback (`_discover_stdlib_modules_from_filesystem()`) in `mlog/content_dataflow.py` for Python `3.9`, where `sys.stdlib_module_names` does not exist.

### Performance
- **Lazy Provenance & Cache Encoding (`a9323bb`)**:
  - Split compact provenance encoding (`split-v1`) and lazy DAG reconstruction avoid allocating `ExplanationStep` objects until explanations are requested.
- **Frontend & Lowering Dispatch (`0a7e914`, `beacb58`, `459da04`, Milestones E–G, I, J, L)**:
  - Replaced generic AST/reflection dispatch with direct type-dispatch tables (`ASTValidator`, `_AST_DISPATCH`, `Compiler`) and single-pass `SourceMap` emission; introduced slotted IR dataclasses on Python 3.10+.
- **Optimizer, Emitter & Validator Hot Paths (`beacb58`, Milestones K, T)**:
  - Milestone K reduced `IROptimizerPipeline` latency by `-38.3%` to `-57.1%` (`large_branchy`: `32.121` → `13.787 ms`).
  - Milestone T precomputed immutable `_RAW_STATIC_INFO`, scoped token/const caches, lazy basic-block setup, exact Phase 1 fixed-point scheduling, and exact-type dispatch, improving all `20 / 20` benchmark workloads (`Opt`: `-3%` to `-28%`, `emit`: `-17%` to `-29%`, `validator`: `-46%` to `-65%`; end-to-end large workloads `-7%` to `-12%`).
- **JVM Test Harness (`MindustryHarness.resetWorld()`, Milestone S)**:
  - Fixed an `O(N^2)` `arc.Events` listener leak (`BlockIndexer` / `WaveSpawner`), cutting `python3 run_tests.py --jvm` from `1197.88s` (`722` tests) to `33.98s` (`726` tests) — a **`35.2×`** speedup.

### Compatibility
- **Python 3.9–3.14 Matrix & Compatibility Remediation (Milestones U, AC–AD, `f085251`, `1ef2ed3`, `cf7d7bf`, `fa51e1c`, `ffc2f73`)**:
  - Replaced PEP 604 `Tuple[str, ...] | List[str]` runtime annotations in `mlog/optimizer.py` with `Union[...]`, guarded dataclass `slots=True` with `_SLOTS_KWARGS`, and added version-aware test guards for PEP 695 syntax, `match`/`case`, `mypy` CLI flags, and Python `3.10+` dataclass `__slots__` assertions.
  - Configured Python `3.9` CI on `ubuntu-22.04` with `requirements-dev.txt` and hardened clean-install wheel/sdist smoke tests in `.github/workflows/ci.yml`.
  - **Verification status**: Runtime-tested across Python `3.9`–`3.14` in GitHub Actions CI run [`51562694627`](https://github.com/annguyen2k8/mlog-py/actions/runs/51562694627) (`6/6` jobs green: `3.9.25` on `ubuntu-22.04`; `3.10.22`, `3.11.18`, `3.12.16`, `3.13.18`, `3.14.11` on `ubuntu-latest`; `1482` ran / `1472` passed / `10` environmental skips / `0` failures per job = `8892` ran / `8832` passed / `60` skipped total; wheel + sdist clean-install smoke passed on every job). Local Termux runtime verification used Python `3.14.10`.
  - **Minor compatibility limitations (AD3/AD4)**: On Python `3.9`, filesystem stdlib discovery does not cover frozen modules, zip-packaged stdlib archives, or non-standard multiarch extension dirs, may include distro packages placed directly inside `stdlib` (e.g., `debpython`), skips `stdlib/lib-dynload` when `stdlib == purelib`, and degrades to `sys.builtin_module_names` if `stdlib`/`platstdlib` are missing or unreadable (Python `3.10+` uses `sys.stdlib_module_names`). In `mlog/beta/__init__.pyi`, `Array` is typed as a factory (`Array: _ArrayFactory`) rather than a generic type annotation, `Array[float](size=2, block="cell1", default=1.0)` remains accepted statically despite raising `ValueError` at runtime, and contextual `BlockArray[str] = Array("cell1", 10, int)` falls through to `BlockArray[Any]`.

### Security / Safety
- **No-`pickle` Persistent Cache & Integrity Verification (`0038f0c`, `9b64fb6`)**:
  - Persistent cache entries (`json` and `sqlite`) use strict JSON schema validation and SHA-256 envelope checksums (`payload_sha256`) with zero `pickle` deserialization; corrupt, truncated, or version-mismatched entries are discarded and safely recomputed.
- **Cross-Process Cache Locking & Graceful Degradation (`9b64fb6`)**:
  - Uses per-directory thread locks plus OS file locks (`fcntl.flock` on POSIX, `msvcrt.locking` on Windows) with bounded `lock_timeout` (`10.0s`), atomic `os.replace`, orphan `.tmp.*.part` reconciliation, and graceful fallback on read-only/disk-full/NFS filesystems.
- **No Arbitrary Code Execution in Static Analysis (`4e4b592`–`502353d`)**:
  - Project/module/import analysis operates purely on Python ASTs and `.mlog` text without executing user source code; dynamic constructs (`importlib.import_module`, `__import__`, `sys.path` mutations, `if TYPE_CHECKING:`, closures, `*args`/`**kwargs`) remain conservatively unresolved.

## [0.9.0] - 2026-11-08

### Added
- **Unified Array Architecture (`mlog.beta`)**:
  - `LocalArray`: High-performance array abstraction backed directly by processor registers, eliminating physical memory block requirements on map for vector math, small lookup tables, and in-register scratch buffers.
  - `BlockArray`: Abstraction backed by physical memory blocks (`cell` and `bank`) with native $O(1)$ read/write instructions and `.fill()` memory initialization.
  - Polymorphic `Array` factory in `mlog.beta` that automatically dispatches to `LocalArray` or `BlockArray` based on the presence of a target block.
  - Generic typing support via `Array[T]`, `LocalArray[T]`, and `BlockArray[T]`.
  - Compile-time constant folding for array properties (`len(arr)`, `arr.size`, `arr.capacity`).
  - Added paired compiler examples: `examples/compiler/beta_local_array.py` and `examples/compiler/beta_block_array.py`.
- **Comprehensive Mindustry Logic API Coverage (53/53 Commands)**:
  - Full audit and support for all 28 Standard processor opcodes and 25 World/Privileged statements in compiler, validator, and decompiler.
  - Complete support for world/privileged processor commands: `setblock`, `setrule`, `playsound`, `setrate`, `fetch`, `sync`, `getflag`, `setflag`, `setprop`, `effect`.
  - Comprehensive documentation of all 53 opcodes with parameter mappings and DSL signatures in `docs/mlog-command-coverage.md`.
  - Added full test coverage suite with 55 dedicated tests in `tests/test_decompiler_api_coverage.py`.
- **Architectural & Audit Documentation**:
  - Codified the Hybrid Array Architecture in `docs/adr/0005-p9-p12-hybrid-array-architecture.md`.

### Changed
- **Decompiler Reconstruction Improvements**:
  - Enhanced reconstruction for `control` commands supporting variable argument arity (3 to 6 operands: `enabled`, `shoot`, `shootp`, `color`, `config`).
  - Restored identifier recognition for color literals in `effect` commands (e.g. `@white`, `@team`).
  - Improved control flow structurer, loop detection, and temporary variable reduction across multi-statement blocks.
- **Typing Stubs and Metadata Synchronization**:
  - Synchronized `mlog.pyi`, `src/mlog.pyi`, and `mlog/__init__.pyi` with `generate_pyi()` SSOT.

## [0.8.1] - 2026-11-01

### Added
- **PyPI Trusted Publishing (OIDC) Workflow**:
  - Automated GitHub Actions workflow (`.github/workflows/publish.yml`) to build, verify, and publish releases to PyPI without API tokens or passwords using short-lived OIDC tokens.
  - Multi-tier pre-publish validation: metadata verification with `twine check --strict`, wheel layout checks with `check-wheel-contents`, and isolated virtualenv smoke tests verifying CLI entrypoints and import cleanliness outside repository workspace.
  - Least-privilege permissions: top-level `permissions: contents: read` and job-scoped `permissions: id-token: write`.
  - Workflow validated using `actionlint` with active `shellcheck` and `pyflakes` rules.
- **Repository Ignore Rules Audit & Hardening**:
  - Comprehensive `.gitignore` audit adding test and type check caches (`.pytest_cache/`, `.mypy_cache/`, `.ruff_cache/`, `.hypothesis/`).
  - Added test coverage artifacts (`.coverage`, `.coverage.*`, `htmlcov/`, `coverage.xml`, `*.cover`).
  - Added packaging caches (`.eggs/`, `*.whl`) and virtualenv backups (`env.bak/`, `venv.bak/`).
  - Added Mindustry harness local developer configurations (`.mindustry.json`) and alternate harness build directories (`.build/`).
  - Added IDE whitelisting allowing shared configurations (`.vscode/settings.json`, `.vscode/tasks.json`, `.vscode/launch.json`, `.vscode/extensions.json`, `.idea/runConfigurations/`, `.idea/codeStyles/`) while ignoring personal workspace states.
  - Added OS and editor artifacts (`*~`, `Thumbs.db`, `Desktop.ini`, `ehthumbs.db`, `._*`).
- **Documentation**:
  - Added official PyPI installation instructions (`pip install mlog-py`) in `README.md`.
  - Documented PyPI Trusted Publisher configuration steps in `README.md`.

## [0.8.0] - 2026-11-01

### Added
- **CLI Compile Stdin Streaming & Shell Piping**:
  - Full support for reading Python source code from standard input (`mlog compile -` or omitted input argument), bringing full symmetry with `mlog decompile`.
  - Automatic piped fallback when piping input without arguments (e.g. `cat script.py | mlog`).
  - Interactive TTY prompts with instructions, `Ctrl+D` (Unix) / `Ctrl+Z (Enter)` (Windows) guides, and `EOF` / `__EOF__` sentinel support on empty lines.
  - Interactive output destination prompt when running in an interactive terminal.
  - Dynamically configured CLI parser `prog` based on invoked script name (`mlog` or `mlog-py`).
- **Compiler Error Diagnostics & Typo Suggestions**:
  - Integrated `difflib.get_close_matches` across `ASTValidator` to suggest the closest matching identifier (`Did you mean '...'?`) on typos across `draw`, `control`, `ucontrol`, `ulocate`, `op`, `cutscene`, `sound`, `music`, `marker`, `Vars`, user-defined `IntEnum` members, and symbols imported from `mlog`.
  - Added user-defined function typo suggestions when `allow_functions=True`.
  - Added compiler-stage attribute typo suggestions for enum registry members (e.g. `Items.coall` -> `Items.COAL`).
  - Added actionable diagnostic hints for unsupported Python heap collections (`list`, `dict`, `set`), explaining Mindustry's flat register/hardware memory model and directing developers to `Array('cell1', size, dtype=...)`.
  - Preserved exact `CompileError` exception hierarchy, location metadata (`filename`, `line`, `col`), and error message prefixes for 100% backward compatibility.
- **`decompile()` Overload Typing & Pyright Verification**:
  - Added `@overload` signatures for `decompile()`: `return_source_map: Literal[False]` resolves strictly to `str`, `return_source_map: Literal[True]` resolves strictly to `Tuple[str, Any]`, and boolean fallback resolves to `Union[str, Tuple[str, Any]]`.
  - PEP 484 explicit re-export `from enum import Enum, IntEnum as IntEnum` in typing stubs.
  - Automated clean-wheel typing verification test (`test_pyright_clean_wheel_typing_verification`) validating the built wheel in an isolated virtual environment against Pyright 1.1.414 with 0 errors and 0 warnings.
- **Canonical Top-Level `mlog/` Package Architecture**:
  - Migrated primary distribution package to top-level `mlog/` namespace, eliminating internal `src` directory from wheel distribution and preventing site-packages pollution.
  - Packaged PEP 561 `py.typed` marker and canonical `mlog/__init__.pyi` typing stubs.
  - Maintained zero-breaking-change backward compatibility for existing `from src.mlog import ...` imports via transparent shim with exact object identity.
  - Dual CLI entrypoints `mlog` and `mlog-py` registered in `pyproject.toml`.
  - Full execution support for `python -m mlog` and `python -m mlog.metadata`.

### Changed
- CLI graceful cancellation: `KeyboardInterrupt` (Ctrl+C) during compilation, decompilation, and JVM engine validation cleanly exits with standard UNIX exit code `130` without raw stack traces.
- Symmetrical documentation in `examples/README.md` showcasing modern `mlog compile` and `mlog decompile` commands alongside piped shell usage.

## [0.7.0] - 2026-10-31

### Added
- **v160.7 `control` Namespace**:
  - Full support for canonical `control` namespace in Python DSL (`control.enabled()`, `control.shoot()`, `control.shootp()`, `control.config()`, `control.color()`) with automatic dummy operand padding matching Mindustry v160.7 engine signatures.
  - Decompiler round-trip recovery for `control` instructions into idiomatic `control.<prop>(...)` methods.
- **Cross-Platform Engine Harness Auto-Discovery & Resilient Windows Daemon**:
  - Auto-discovers compiled Mindustry core classes and Arc library jars across sibling folders, Gradle cache, and explicit configs (`.mindustry.json`).
  - Hardened Windows daemon lifecycle with strict discovery, process cleanup, and daemon reuse.
  - Replaced Termux-specific fixtures with cross-platform tests (preserving byte-identical BOM handling).
- **v160.7 Engine Semantics & Sensor Alignment**:
  - `status clear` boolean flag now strictly emits literal `"true"`/`"false"` matching `Boolean.valueOf()` parsing in the JVM engine, restoring exact decompiler round-trips.
  - `marker.texture` emits `p1=printFlush` and `p2=name` per upstream v160.7 `LMarkerControl.texture` signature.
  - Exposed privileged `@cameraX`, `@cameraY`, `@cameraWidth`, `@cameraHeight` in `SensorProperty` and registry extractor.
- **Complete Mindustry v160.7 Opcode Coverage Audit**:
  - Fully audited all 53 opcodes (28 standard, 25 world processor) in `docs/mlog-command-coverage.md`.
  - Updated World Processor table with 7-column matrix documenting exact v160.7 MLog syntax, compiler intrinsics, source references, and regression tests.
  - Documented deliberate architectural boundaries (World Processor `#processor: world` privilege requirement, 1:1 intrinsic mapping) and API gaps (`@queries` internal buffer protocol).
- **Shared Agent Memory & Handoff Protocol**:
  - Added filesystem Markdown shared agent memory (`AGENTS.md`, `.agents/memory/context.md`, `.agents/memory/handoff.md`, ADR index, and structural tests) facilitating pair-programming handover between Antigravity and OpenCode.
- **Documentation & Walkthrough Synchronization**:
  - Synchronized `README.md` decompiler flags and Thorium reactor safety controller walkthrough with exact CLI, API, and example files.
  - Added explicit note clarifying that decompiler output recovers semantic equivalence with minimal imports rather than character-for-character original formatting.

## [0.6.0] - 2026-10-19

### Added
- **`enum.IntEnum` Named Constants Support**:
  - Full support for `from enum import IntEnum` and `class State(IntEnum): ...` lowering member references directly to compile-time integer constants with zero runtime objects or heap allocations in Mlog.
  - Safe static evaluation for integer expressions, bitwise flags (`1 << 0`, `FLAG_A | FLAG_B`), arithmetic, unary inversion (`~`), and references to earlier members of the same enum.
  - Independent `NamedConstantRegistry` symbol table architecture keeping constant resolution decoupled from specific AST nodes.
  - Strict compile-time validation rejecting unsupported base classes (`Flag`, `StrEnum`, `Enum`), multiple inheritance, methods, decorators, member reassignments, dynamic expressions, or standalone enum values.
- **Ultra-Fast Persistent Mindustry JVM Daemon & Test Tiering**:
  - Re-architected `tools/harness/MindustryHarness.java` with a persistent `--daemon` protocol and isolated world reset (`resetWorld()`).
  - Implemented unbuffered raw binary IPC in `src/mindustry_validator.py` with automatic timeout handling, crash recovery, and seamless one-shot fallback.
  - Accelerated full test suite execution from ~29.4 minutes to ~50-80 seconds (over 20x speedup) on Termux/Android ARM64.
  - Added tiered test runner `run_tests.py` supporting `--fast` (pure Python in ~13s), `--jvm` (Mindustry runtime in ~70s), and `--all` (full suite in ~80s).
- **Tier 4 World Processor & Map Scripting (25 Privileged Statements)**:
  - Complete support across Validator, Registry, AST Parser, Compiler, Decompiler, and IDE Stubs for all 25 privileged statements:
    - **World State Manipulation**: `query`, `getblock`, `setblock`.
    - **Unit & Combat Spawning**: `spawn`, `bullet`, `status`, `explosion`.
    - **Rule Management & Entity Queries**: `setrule`, `getflag`, `setflag`, `setprop`, `fetch`, `sync`.
    - **Weather & World Effects**: `weathersense`, `weatherset`, `spawnwave`, `effect`.
    - **UI Messaging & Cutscenes**: `message`, `cutscene`, `setrate` (scaling to 1000 IPT on World Processor).
    - **Audio, Objective Markers & Network Data**: `playsound`, `playmusic`, `makemarker`, `setmarker`, `localeprint`, `clientdata`.
- **100% Opcode Coverage Verification (53/53 Statements)**: Direct parity with Mindustry v160.7 `LogicIO.allStatements` covering all 28 Standard opcodes and 25 World/Privileged statements with roundtrip decompilation and JVM execution.
- **JVM-Backed World Processor Test Harness**: Extended `MindustryHarness.java` with mock audio/assets, objective markers state export, dynamic rules, and world processor building configuration.
- **`unpackcolor` Tuple Unpacking**: `r, g, b, a = unpackcolor(color)` now lowers to the same single Mindustry `unpackcolor r g b a value` instruction as the existing statement form. Exactly 4 targets are required; target count, duplicate target names, keyword arguments, and non-name targets are rejected at parse time. `ColorChannels` (an `r`/`g`/`b`/`a` `NamedTuple`) is exported so the expression form also runs under plain CPython.
- **CLI `--no-functions` Flag**: Opt-out for function definitions and `return` statements.
- **`examples/compiler/color_channels.py`**: Paired `.py` / `.mlog` example for `packcolor` + `unpackcolor` unpacking.
- **Decompiler temporary inlining into raw instructions**: A single-use compiler temporary feeding a plain `OPERAND` position of a raw instruction is now folded into the Python expression, so `print __tmp2` recovers as `print(r + g + b + a)`. Gated by the new `semantics.is_safe_inline_expression` predicate shared with the renderer, so comparisons, booleans, calls, and other non-arithmetic values are never inlined and never re-quoted into strings. Control-flow opcodes (`jump`/`stop`/`end`) and non-`OPERAND` roles (destinations, hardware links, enum selectors) are never rewritten.
- **`src/decompiler/naming.py`**: Renames preserved compiler temporaries (`__tmpN`) to valid Mindustry Logic DSL identifiers (`tmp_val_N`) with a deterministic, collision-free, 1:1 mapping applied to every read, write, and instruction operand. Temporaries that exist only in an elidable `ulocate` output slot keep their original name so `instruction_to_python` can still drop them.
- **CLI Stdin & Copy-Paste Decompilation**:
  - `mlog-py decompile` without positional arguments or with `-` now reads MLog directly from `sys.stdin`.
  - Full support for piped streams (`cat code.mlog | mlog-py decompile`) and interactive terminal paste with guidance printed to `sys.stderr` and sentinel termination (`EOF` or `__EOF__`).
  - Standard exit codes: `0` on success, `1` on empty input or syntax error, `130` on `KeyboardInterrupt` (Ctrl+C).
  - Safe `-o` flag support when reading from stdin, and graceful `BrokenPipeError` handling.
- **Advanced Loop Decompiler & Semantic Control Flow**:
  - Deterministic reconstruction of top-tested `while` loops, inlining safe compiler-generated condition temporaries without moving loop-modified variables into conditions.
  - Safe handling of loop header I/O side-effects (`read`, `sensor`, `getlink`): reconstructed as `while True:` where pre-instructions execute before `if exit_cond: break`, completely eliminating `undefined variable` errors.
  - Robust bottom-tested loops (`do-while` / conditional latch) structured cleanly as `while True: ... if not (latch_cond): break`.
  - Scoped `break` and `continue` isolation across nested loops and conditional branches.
  - Clean unquoted fallback in `UnstructuredNode` emitting semantic `jump(...)` calls (`jump(1, "equal", y, 2)`) preserving exact round-trip bytecode without quoting identifiers.
- **Enhanced `draw.clear()` API**:
  - `draw.clear(r=0, g=0, b=0, a=0)` in both compiler and decompiler supporting 0 to 4 arguments (DSL accepts RGBA for color compatibility, compiling to standard Mindustry RGB opcode `draw clear r g b 0 0 0`) with complete typing stubs (`mlog.pyi`).
- **Comments to Print Compilation (`--comments-to-print`)**:
  - Added CLI and compiler flag `--comments-to-print` allowing Python `# comments` to be lowered into runtime Mindustry `print "comment"` instructions.
- **Dataflow Expression & Alias Simplification (`--simplify-expressions`)**:
  - Phase 3 dataflow pass safely inlining single-use temporaries into arithmetic/logic expressions, constant folding pure expressions, and eliminating redundant aliases (`b = g`).
- **Decompiler Canonical Method Aliases**:
  - Recovers idiomatic Pythonic method calls for `ucontrol` (`ucontrol.move()`, `ucontrol.approach()`, etc.) and `draw` (`draw.clear()`, `draw.color()`, etc.) instead of generic opcode calls.
- **Decompiler 53/53 Opcode Parity & Regression Suite**:
  - Comprehensive coverage test suite (`tests/test_decompiler_full_coverage.py`) verifying round-trip semantic equivalence across all 53 Mindustry v160.7 opcodes, structured control flow recovery, and parser error boundaries.
  - Automated CLI test suite (`tests/test_cli_decompile_stdin.py`) covering all stdin, piped, interactive, sentinel, and error scenarios.
  - Dedicated loop regression suite (`tests/test_decompiler_loops.py`) with 22 edge-case and roundtrip tests.
  - Automated test suite expanded to **1,249 automated tests** with 100% pass rate.

### Fixed
- **CLI Could Not Compile Function Definitions**: `mlog-py compile script.py` always ran with `allow_functions=False`, so every `def` statement failed with `unsupported Python feature: function definition` even though the compiler fully supports user-defined functions. The CLI now enables function support by default (matching the documented Python subset and `examples/compiler/functions.py`) and exposes `--no-functions` to restore the strict subset. The Python API default (`compile_py(..., allow_functions=False)`) is unchanged.
- **FunctionAnalyzer Loop Latch Truncation**: Loop latch detection in `FunctionAnalyzer` previously scanned forwards, mistaking early `continue` jumps targeting the loop header for the outer loop latch. This cut the loop body short and dropped all subsequent statements. Reversed latch search resolves the true bottom-most loop latch and preserves all instructions.
- **Decompiler Emitted Reserved Compiler Temporaries**: Preserved `__tmpN` assignments produced Python the compiler refused to recompile (`variable name '__tmp0' is reserved for compiler temporaries`), so `examples/compiler/array_memory.mlog`, `examples/compiler/aug_assign.mlog`, and `examples/compiler/color_channels.mlog` could not complete an MLog → Python → MLog round-trip. All compiler examples now decompile to valid, recompilable Python, and `color_channels.mlog` round-trips byte-for-byte.
- **Inlined Operands Silently Quoted Into Strings**: Without the shared predicate, folding a comparison or a boolean-bearing expression into an operand rendered it as a string literal (e.g. `write("i > 5", "cell1", 0)`), changing program semantics.
- **`src/parser.py` Missing `Union` Import**: `_validate_unpacking_assign` annotated its target with `Union`, which was never imported. This was masked by PEP 649 lazy annotation evaluation on Python 3.14 and would raise `NameError` at import time on Python 3.9-3.13.

### Known Issues
- `examples/compiler/special_constants.mlog` does not round-trip byte-for-byte: `set copper_name @copper` recovers as `copper_name = '@copper'` and recompiles to `set copper_name "@copper"`, a quoted string. At runtime the variable then holds `copper` instead of `@copper`. This is a pre-existing `@`-token quoting limitation, unrelated to compiler temporaries.

## [0.5.0] - 2026-10-12

### Added
- **Mindustry v8 Instructions & Intrinsics**:
  - `packcolor(r, g, b, a)` and `unpackcolor(r, g, b, a, color)` for 64-bit packed double color manipulation with multi-destination variable recovery in decompiler.
  - `printchar(val)` for single character and custom Mindustry emoji output into print buffer.
  - `format(val)` for replacing `{0}`..`{9}` placeholders in the print buffer.
  - `setrate(ipt)` for setting processor execution rate (up to 1000 instructions per tick).
  - Native `select(dest, op, comp0, comp1, a, b)` intrinsic matching Mindustry v8 selection instruction.
- **Python f-Strings (`ast.JoinedStr`)**:
  - Direct lowering of Python f-strings into optimized `print` text buffers and `format` sequences.
  - Strict left-to-right evaluation order preservation for expressions with side-effects.
  - Automatic brace escaping (`{{` -> `{`, `}}` -> `}`) and compile-time validation rejecting unsupported format specifiers or f-strings exceeding 10 placeholders.
- **Python Ternary Expressions (`a if cond else b`)**:
  - Lowering pure ternary expressions directly to branchless `select` instructions without jumps.
  - Conservative purity analysis automatically falling back to jump-based ladders for impure expressions (side-effects, function calls, memory writes, potential division by zero).
- **Sound `is` and `is not` Semantics**:
  - Lowering `is` to Mindustry `strictEqual` without float epsilon tolerance.
  - Sound lowering of `is not` across all expression and control-flow contexts (`if`, `while`, compound `and`/`or`, `not`, assignment) via `strictEqual` with safe inversion jumps, completely avoiding Mindustry engine's `notEqual 0 null` bug.
  - JVM runtime verification tests against Mindustry v160.7 engine.
- **Augmented Assignment Operators (`+=`, `-=`, etc.)**:
  - Full support for 12 augmented assignment operators (`+=`, `-=`, `*=`, `/=`, `//=`, `%=`, `**=`, `&=`, `|=`, `^=`, `<<=`, `>>=`) on scalars and memory array elements.
  - Strict single-evaluation for subscripted array elements (`arr[expr] += val`) reusing offset registers.
  - Compile-time dtype validation across `int`, `float`, and `bool` arrays.
- **Compile-Time Constant Folding**:
  - Static folding for pure arithmetic, bitwise, unary, and comparison expressions.
  - Guards against non-finite floats (`inf`, `-inf`, `nan`) and safe 64-bit integer boundaries.
- **Canonical `Vars` API**:
  - Type-safe object-oriented access to Mindustry built-in variables (`Vars.this`, `Vars.time`, `Vars.counter`, `@thisx`, `@thisy`, etc.) with decompiler round-trip recovery.
- **CLI & Packaging Enhancements**:
  - System clipboard integration (`--clipboard`, `-c`) across Linux, macOS, Windows, and Termux.
  - Dynamic `__version__` resolution and CLI `--version` / `-V` flags.
  - Synchronized typing stubs (`mlog.pyi`, `src/mlog.pyi`) and `MANIFEST.in`.
  - Automated test suite expanded from 446 tests (at `v0.4.0`) to **729 automated tests**.

### Fixed
- **Modulo Operator Semantics (`op emod`)**:
  - Mapped Python `%` and `%=` to Mindustry v8 `op emod` instruction to guarantee Python's floored modulo semantics for negative dividends.
- **Nested `packcolor` Expressions**:
  - Fixed temporary variable allocation when `packcolor` is nested inside expressions or function arguments.
- **String Literal CRLF Normalization**:
  - Standardized newline escaping in compiler and validator, normalizing CRLF/CR to `\n` to prevent Mindustry's in-game `Missing closing quote "` syntax error.
- **Unterminated String Validation**:
  - Added strict syntax checking in validator for unterminated string literals.
- **Dual-Purpose Sensor Properties**:
  - Supported automatic resolution for dual-purpose sensor properties and token normalization.

## [0.4.0] - 2026-10-10

### Added
- **Memory Cell/Bank Array Abstraction**:
  - High-level `Array("cell1", size=10, dtype=...)` abstraction supporting `int`, `float`, and `bool` dtypes.
  - Compile-time contiguous layout tracking, capacity validation (64 for cells, 512 for banks), base offset calculations, and static index bounds checking.
- Automated test suite expanded to 446 tests.
