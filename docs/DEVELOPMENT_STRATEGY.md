# Development Strategy, Technical Debt & Branch Architecture

- **Baseline Release**: `v0.11.0` (tag `v0.11.0` → commit `e65aac6`; `main` HEAD pre-Milestone 1: `a754e99`)
- **Target Engine Baseline**: Mindustry v8 (`v160.7`, pinned in [ADR-006](adr/0006-mindustry-baseline-policy.md))
- **Python Support Policy**: `requires-python = ">=3.11"` (CI-verified on `3.11`–`3.14`; `3.15` deferred/unsupported)
- **Next Release Version**: **Unassigned** (versioning will be chosen later from actual merged changes and SemVer impact)

---

## 1. Verified Repository Architecture

Independently verified against `main` (`a754e99`) prior to Milestone 1 documentation cleanup:

| Dimension | Verified State |
| :--- | :--- |
| **Canonical Package (`mlog/`)** | 53 tracked files (`51,999` LOC across `.py`/`.pyi`), PEP 561 `py.typed`, zero runtime dependencies (`Requires-Dist: None`), packaged exclusively via `[tool.setuptools.packages.find] include = ["mlog*"]`. |
| **Mirror & Shim (`src/`)** | 51 tracked files: `src/__init__.py` forwards `src.<mod>` to `mlog.<mod>` via `sys.modules` for runtime identity, while `48/50` common modules + `src/mlog.py == mlog/__init__.py` + `src/mlog.pyi == mlog/__init__.pyi == mlog.pyi` are maintained byte-for-byte identical. Excluded from wheels; `src/mlog.pyi` is still included in sdists via `MANIFEST.in`. |
| **Public API Surface** | `mlog.__all__`: `150` sorted symbols (including `14` internal `_XCallable` protocol classes); `mlog.content.__all__`: `54`; `mlog.decompiler.__all__`: `71`; `mlog.optimizer.__all__`: `15`; `mlog.beta.__all__`: `3`. |
| **Protected Generated Stubs (7)** | `mlog.pyi`, `mlog/__init__.pyi`, `src/mlog.pyi`, `mlog/mlog_registry.pyi`, `src/mlog_registry.pyi`, `mlog/content/__init__.pyi`, `src/content/__init__.pyi` (SSOT: `python -m mlog.metadata`, excluded from Ruff/`isort`). Hand-maintained stubs (`mlog/beta/__init__.pyi`, `mlog/decompiler/__init__.pyi`, and `src/` mirrors) remain linted. |
| **Compiler & Optimizer** | `mlog/parser.py` (1,327 LOC) → `mlog/compiler.py` (7,517 LOC, `ConstantFolder`, native chained comparisons, post-test loop rotation, `mlog.beta` arrays, `mlog.content` integration) → `mlog/optimizer.py` (1,706 LOC, `optimize=False` default `PassThroughOptimizer`; opt-in `IROptimizerPipeline` 5-pass fixed-point) → `mlog/emitter.py` (131 LOC) → `mlog/validator.py` (541 LOC, direct `validate_ir`). |
| **Decompiler** | 5-phase pipeline under `mlog/decompiler/` (`parser`, `cfg`, `structurer` 1,858 LOC, `dataflow` 1,114 LOC, `naming`, `function_analyzer`, `sourcemap`, `semantics`, `content_resolver`, `dsl_symbols`). Upholds strict zero-guessing (`UnstructuredNode` fallback). |
| **Static Content & Analysis Stack** | `mlog/content/` (static Mindustry `v160.7` DB), `mlog/content_analyzer.py` (1,839 LOC), `mlog/content_validator.py` (1,613 LOC), `mlog/content_dataflow.py` (7,873 LOC — dataflow + cross-module interprocedural + Tarjan SCC), `mlog/content_explain.py` (449 LOC), `mlog/content_cache.py` (3,027 LOC — JSON `split-v1` + SQLite WAL). |
| **Test & CI Infrastructure** | `140` test modules (`2,233` tests: `1,498` `--fast` + `735` `--jvm`); `76` test modules still import `src.*`. GitHub Actions `.github/workflows/ci.yml` runs `6` required jobs (`lint` Ruff+`isort`, Python `3.11`–`3.14` `--fast` + wheel/sdist smoke, `jvm-v160-7` on Python `3.13`/JDK `21`). `.github/workflows/mindustry-v160-9.yml` runs isolated experimental `v160.9` checks on manual dispatch / weekly schedule. |
| **Static Quality Baseline** | `ruff check .`: `0` errors (`UP007` 224 + `UP045` 1,326 deferred); `isort --check-only .`: `0` errors; `mypy --no-native-parser --explicit-package-bases mlog/`: **`784` errors across `14` internal files** (public API + content modules are clean). `0` `TODO`/`FIXME`/`HACK`/`XXX` comments in `mlog/`. |
| **Local Git Branches** | `main` (`a754e99`, synced with `origin/main`) plus 3 legacy already-merged local branches (`feature/array`, `feature/aug-assign`, `feature/constant-folding`). Remote has only `origin/main`. |

### Architectural Complexity Hotspots

| File | LOC | Largest Functions (LOC) | Impact on Parallel Development |
| :--- | ---: | :--- | :--- |
| `mlog/content_dataflow.py` (+ `src/`) | 7,873 | `resolve_project_modules` (928), `_extract_local_module_static` (617), `eval_python_expr` (512), `_walk_stmts_flow` (472) | High merge-conflict zone for analysis work |
| `mlog/compiler.py` (+ `src/`) | 7,517 | `compile_call` (1,667), `compile_expr` (345), `compile_draw_method` (313), `compile_assignment` (279) | Highest merge-conflict zone; `370` mypy errors |
| `mlog/metadata.py` (+ `src/`) | 4,705 | `generate_pyi` (805), `generate_content_pyi` (406), `generate_registry_pyi` (148) | Touches all 7 generated `.pyi` stubs |
| `mlog/content_cache.py` (+ `src/`) | 3,027 | Storage/lock/envelope orchestration | Isolated to caching workstreams |
| `mlog/decompiler/structurer.py` (+ `src/`) | 1,858 | `_structure_range` (997) | High conflict zone for CFG/control-flow changes |
| `mlog/optimizer.py` (+ `src/`) | 1,706 | `_optimize_impl` (439), `analyze_liveness` (226) | `217` mypy errors (mostly `type(x) is ...` narrowing) |

---

## 2. Feature Discovery & Technical Debt Inventory

Every candidate below is grounded in direct codebase, test, or CI inspection. No speculative features were invented to pad the roadmap.

### Priority Definitions
- **P0**: Correctness or serious reliability defects (e.g., silent invalid bytecode emission, masked tests, broad exception misattribution).
- **P1**: Essential capabilities, API parity gaps, CI/packaging hygiene, and foundational maintainability needed for safe branch-based development.
- **P2**: Important quality, performance, typing, diagnostic, and workflow improvements.
- **P3**: Optional, deferred, or experimental work with external dependencies or high design cost.

---

### P0-1: Validate `message()` and `cutscene()` Mode/Action Tokens & Fix Masked `B017` Tests

1. **Existing behavior**: `compile_py('from mlog import message\nmessage("invalid_type", 3)\n')` silently compiles to `message invalid_type 3 @wait`, and `compile_py('from mlog import cutscene\ncutscene("nonexistent_action")\n')` silently compiles to `cutscene nonexistent_action 0 0 0 0`. Meanwhile, `tests/test_tier4_messaging_and_cutscene.py:255,260` calls `Compiler().compile("<str>")` (which raises `AttributeError` because `Compiler.compile` expects `ast.Module`) inside `assertRaises(Exception)` (`# noqa: B017`).
2. **Actual limitation**: Invalid World Processor `message` types and `cutscene` actions bypass compile-time validation and emit invalid MLog bytecode that Mindustry rejects at runtime, while the intended regression test passes vacuously due to an `AttributeError`.
3. **Evidence**: Live reproduction (`compile_py` emitted both invalid strings verbatim); `tests/test_tier4_messaging_and_cutscene.py:248-262`; tracked in archived Milestones B3, B3R, B7 (`C6`), B8, and B11.
4. **Expected benefit**: Fails fast with clear `CompileError` (and typo suggestion via `difflib`) for invalid `message`/`cutscene` modes; removes both `# noqa: B017` suppressions and replaces them with genuine `CompileError` assertions.
5. **Implementation complexity**: Low (validate string literal mode/action against `MessageType`/`CutsceneAction` registry sets while allowing dynamic variables if Mindustry permits or matching sibling intrinsic rules).
6. **Regression risk**: Low (check existing valid `message`/`cutscene` tests and `test_decompiler_full_coverage.py` round-trips).
7. **Dependencies**: None.
8. **Likely affected modules**: `mlog/compiler.py`, `src/compiler.py`, `mlog/parser.py`, `src/parser.py`, `tests/test_tier4_messaging_and_cutscene.py`.
9. **Acceptance criteria**: Invalid literal `message`/`cutscene` tokens raise `CompileError`; valid enum and string modes (`announce`, `toast`, `notify`, `mission`, `pan`, `zoom`, `stop`, etc.) continue compiling identically; both `# noqa: B017` lines are removed.
10. **Required validation**: `ruff check .`, `isort --check-only .`, mirror parity diff, `python3 run_tests.py --all` (including `test_tier4_messaging_and_cutscene` on JVM).

---

### P0-2: Narrow Broad Exception Catches in Content Cache & Analyzer

1. **Existing behavior**: `mlog/content_cache.py:1795` wraps `child.unlink()` in a broad `except Exception:`, and `mlog/content_analyzer.py` classifies unexpected non-parse exceptions under `reason="parse_error"` in skipped-file reporting.
2. **Actual limitation**: Genuine programming errors (`TypeError`, `AttributeError`, `MemoryError`) or unexpected filesystem/bug states can be silently swallowed or misreported as user syntax errors.
3. **Evidence**: Audited in Milestones B3R (`# noqa: BLE001` review), B7 (`C10`), and B8 §3.4; `mlog/content_cache.py` and `mlog/content_analyzer.py`.
4. **Expected benefit**: Accurate error classification for `analyze_project` / `validate_project` callers and narrower `OSError`-scoped cleanup in cache eviction without breaking graceful degradation.
5. **Implementation complexity**: Low.
6. **Regression risk**: Low (preserve all existing graceful-degradation tests for `EROFS`, `EACCES`, `ENOSPC`, corrupt JSON/SQLite).
7. **Dependencies**: None.
8. **Likely affected modules**: `mlog/content_cache.py`, `src/content_cache.py`, `mlog/content_analyzer.py`, `src/content_analyzer.py`, `tests/test_content_cache*.py`, `tests/test_project_content_analysis.py`.
9. **Acceptance criteria**: Cache file cleanup catches `OSError` specifically; non-`SyntaxError`/`UnicodeDecodeError` failures in analyzer are not mislabeled as `"parse_error"`; graceful degradation invariants remain 100% intact.
10. **Required validation**: `ruff check .`, `isort --check-only .`, mirror parity, `mypy --no-native-parser` on content modules, `python3 run_tests.py --fast`.

---

### P1-1: Export `Vars.queries` (`@queries`) in Registry & Stubs

1. **Existing behavior**: `query.circle(...)` and `query.rect(...)` populate Mindustry's built-in `@queries` buffer, yet `hasattr(mlog.Vars, "queries")` is `False`. Users must pass raw `"@queries"` strings to `sensor(..., "@queries", SensorProperty.SIZE)` and `read(..., "@queries", i)`.
2. **Actual limitation**: Sole remaining partial-support API gap across all 53 Mindustry `v160.7` opcodes (`52/53` full support, `1/53` partial).
3. **Evidence**: Live check (`has Vars.queries: False`); documented explicitly in `docs/mlog-command-coverage.md` §1.2, §2.7, and §4.7.
4. **Expected benefit**: Achieves 53/53 typed DSL parity with Mindustry `v160.7`, providing IDE autocomplete, read-only write protection (`Vars.queries = ...` rejected), and clean round-trip semantics.
5. **Implementation complexity**: Low–Medium (must verify `@queries` definition in Mindustry `v160.7` `GlobalVars.java` / `LStatements.java`, add to `mlog_registry.py` + `metadata.py`, and regenerate the 7 `.pyi` stubs via `python -m mlog.metadata`).
6. **Regression risk**: Medium (regenerates protected `.pyi` stubs — requires explicit stub regeneration review and stub isolation test verification).
7. **Dependencies**: Requires explicit authorization to regenerate the 7 `.pyi` stubs; verify against Mindustry `v160.7` JVM.
8. **Likely affected modules**: `mlog/mlog_registry.py`, `src/mlog_registry.py`, `mlog/metadata.py`, `src/metadata.py`, 7 generated `.pyi` stubs, `docs/mlog-command-coverage.md`, `docs/compiler.md`, `tests/test_vars_api.py`, `tests/test_tier4_world_state.py`.
9. **Acceptance criteria**: `Vars.queries` compiles to `@queries` in `sensor`/`read`, rejects writes with `CompileError`, executes on Mindustry `v160.7` World Processor JVM, and passes `test_imports_and_stub.py` and `test_public_api_contracts.py`.
10. **Required validation**: `python3 -m mlog.metadata`, `ruff check .`, `isort --check-only .`, mirror parity, `python3 run_tests.py --all`.

---

### P1-2: CI Test-Tier Skip Hygiene, Scaling-Test Stability & Mirror-Parity Gate

1. **Existing behavior**:
   - Every pure-Python CI job (`run_tests.py --fast`) skips `10` tests: `9` Mindustry-dependent tests living outside `JVM_TEST_MODULES` (`test_block_array.py`: 2, `test_local_array.py`: 1, `test_unified_array.py`: 2, `test_p5_remediation.py`: 2, `test_int_enum.py`: 1, `test_content_api.py`: 1) plus `1` optional `pyright` test.
   - `test_linear_scaling_and_memory` uses a single timing sample and can jitter up to `3.21x` under load (Milestone AM).
   - `mlog/` ↔ `src/` mirror parity (`48/50` + `src/mlog.py == mlog/__init__.py` + `mlog/__init__.pyi == src/mlog.pyi == mlog.pyi`) is checked manually rather than enforced as a dedicated automated unit test in CI.
   - `.github/workflows/mindustry-v160-9.yml` has never been manually dispatched end-to-end.
2. **Actual limitation**: Pure-Python CI emits noisy skips (and hides those 9 JVM tests from `run_tests.py --jvm`!), mirror drift could sneak into a PR undetected, and `mindustry-v160-9.yml` remains unverified remotely.
3. **Evidence**: `run_tests.py:15-64`, `tests/` skip audit (`12` decorators + `self.skipTest` calls), ADR-006 Consequences, Milestones AM, AN, B11.
4. **Expected benefit**: Clean `0`-skip Mindustry separation between `--fast` and `--jvm` (giving `jvm-v160-7` CI coverage of those 9 tests too!), automated PR guard against `mlog/`↔`src/` mirror drift, reduced timing flakiness, and verified `v160.9` workflow.
5. **Implementation complexity**: Low–Medium.
6. **Regression risk**: Low (pure test/CI organization; zero runtime code changes).
7. **Dependencies**: None.
8. **Likely affected modules**: `run_tests.py`, split JVM test modules (e.g., `tests/test_array_jvm.py` or method-level tiering), `tests/test_mirror_parity.py` (new), `tests/test_milestone_t_perf.py` (or scaling test file), `.github/workflows/ci.yml`.
9. **Acceptance criteria**: `run_tests.py --fast` has `0` Mindustry-checkout skips; all moved JVM tests execute under `run_tests.py --jvm` (`0` skips in CI); automated mirror-parity test fails immediately if any `mlog/`/`src/` pair diverges; `mindustry-v160-9.yml` completes a manual dispatch run.
10. **Required validation**: `ruff check .`, `isort --check-only .`, `python3 run_tests.py --fast`, `python3 run_tests.py --jvm`, `python3 run_tests.py --all`, manual `workflow_dispatch` on `mindustry-v160-9.yml`.

---

### P1-3: Sdist & Release-Workflow Packaging Hygiene

1. **Existing behavior**: `MANIFEST.in` contains `include src/mlog.pyi`, causing every sdist (`mlog_py-0.11.0.tar.gz`) to bundle `1` non-installed `src/` file (while wheels have `0` `src/` files). Also `CHANGELOG.md` is omitted from sdist, and `.github/workflows/publish.yml` smoke-tests only the wheel (not the sdist) and does not assert `github.ref_name == f"v{mlog.__version__}"`.
2. **Actual limitation**: Sdist leaks a legacy `src/` file and `publish.yml` lacks automated sdist install smoke testing and tag/version parity guardrails.
3. **Evidence**: `MANIFEST.in:1-4`, `.github/workflows/publish.yml:30-52`, Milestones W, X, B11 §5.
4. **Expected benefit**: Clean `src`-free sdists, verified sdist installation at publish time, and impossible tag/version mismatch during releases.
5. **Implementation complexity**: Low.
6. **Regression risk**: Low (verify `tests/test_packaging_and_wheel.py` and `test_imports_and_stub.py` still pass with sdist install).
7. **Dependencies**: None.
8. **Likely affected modules**: `MANIFEST.in`, `.github/workflows/publish.yml`, `tests/test_packaging_and_wheel.py`.
9. **Acceptance criteria**: Built sdist contains `0` `src/` entries; wheel and sdist both pass `twine check --strict` and clean-venv smoke; `publish.yml` validates sdist install and tag-to-version equality.
10. **Required validation**: `python3 -m build`, clean-venv wheel + sdist smoke tests, `tests/test_packaging_and_wheel.py`, `ruff check .`, `isort --check-only .`.

---

### P1-4: Modularize Core Monoliths (`compiler.py`, `content_dataflow.py`, `decompiler/structurer.py`)

1. **Existing behavior**: Three core modules have grown into large single-file monoliths: `mlog/content_dataflow.py` (`7,873` LOC, 5 functions `447`–`928` LOC), `mlog/compiler.py` (`7,517` LOC, `compile_call` is `1,667` LOC), and `mlog/decompiler/structurer.py` (`1,858` LOC, `_structure_range` is `997` LOC)—each duplicated byte-for-byte in `src/`.
2. **Actual limitation**: Any two parallel compiler or analysis branches collide in the same file, code review complexity is high, and incremental testing/typing is harder than necessary.
3. **Evidence**: Direct AST/LOC audit on `main` (`a754e99`): `mlog/compiler.py` `7,517` LOC (`compile_call` `1,667` LOC), `mlog/content_dataflow.py` `7,873` LOC (`resolve_project_modules` `928` LOC), `mlog/decompiler/structurer.py` `1,858` LOC (`_structure_range` `997` LOC).
4. **Expected benefit**: Dramatically reduces cross-branch merge conflicts, isolates intrinsic lowering (`_compiler_intrinsics.py` / namespace handlers) from control flow/expressions, and keeps `public API` imports 100% unchanged.
5. **Implementation complexity**: High (must preserve byte-for-byte emitted MLOG, exact error messages/locations, benchmark latency, and `mlog/`↔`src/` mirror parity including `src/__init__.py` forwarding list).
6. **Regression risk**: Medium–High if done all at once; Low–Medium if split into pure behavior-preserving extraction branches (one subsystem per branch: first `compiler.py`, separately `content_dataflow.py`, separately `structurer.py`).
7. **Dependencies**: Should execute *after* P0-1 (`fix/messaging-cutscene-validation`) and P1-2 (automated mirror-parity test) so parity and validation are locked in first.
8. **Likely affected modules**: `mlog/compiler.py` + extracted internal helpers, `mlog/content_dataflow.py` + extracted helpers, `mlog/decompiler/structurer.py`, `src/` mirrors, `src/__init__.py`.
9. **Acceptance criteria**: Zero behavioral changes (byte-identical MLOG across all `20` benchmark workloads and `32` corpus files, `<= 3%` compile-time variance), `0` public API changes, all `2,233+` tests pass.
10. **Required validation**: `ruff check .`, `isort --check-only .`, `tools/benchmark_compiler.py`, mirror parity, `python3 run_tests.py --all`.

---

### P1-5: Internal `mypy` Type-Safety Remediation & `mlog.beta` Stub Edge Cases

1. **Existing behavior**: Running `python3 -m mypy --no-native-parser --explicit-package-bases mlog/` reports **`784` errors across `14` internal files** (`370` in `compiler.py`, `217` in `optimizer.py`, `93` in `parser.py`, `24` in `decompiler/structurer.py`, `23` in `validator.py`, `19` in `mindustry_validator.py`, `9` in `emitter.py`, `8` in `function_analyzer.py`, `7` each in `dsl_symbols.py`/`dataflow.py`, `3` in `metadata.py`, `2` in `naming.py`, `1` each in `comments.py`/`function_ir.py`), mostly `attr-defined` (`458`, e.g., `type(x) is Cls` not narrowing in `mypy`), `union-attr` (`116`), and `arg-type` (`102`). Separately, `mlog/beta/__init__.pyi` has 2 documented overload edge cases (`Array[float](size=2, block="cell1", default=1.0)` statically accepted; contextual `BlockArray[str] = Array("cell1", 10, int)` widening to `BlockArray[Any]`).
2. **Actual limitation**: Type checking cannot be enforced across the full `mlog/` package in CI (only `mlog/content/` and public API contracts are currently `mypy`-clean), allowing subtle `None`-dereference or union bugs to go uncaught in compiler/decompiler/optimizer passes.
3. **Evidence**: Live `mypy --no-native-parser --explicit-package-bases mlog/` run (`784` errors in `14/47` files); `mlog/beta/__init__.pyi`; `docs/RELEASE_NOTES_0.11.0.md` Known Limitations.
4. **Expected benefit**: Enables package-wide `mypy` gating in CI and catches real `None`/union defects (e.g., `structurer.py` `MlogInstruction | None` attribute accesses) before runtime.
5. **Implementation complexity**: Medium–High (best phased by subsystem: decompiler `49` errors → validator/emitter/mindustry_validator `51` errors → optimizer `217` errors → parser `93` errors → compiler `370` errors, while keeping `type(x) is ...` hot-path speed via `cast` or typed local bindings where benchmarks require).
6. **Regression risk**: Low–Medium (watch hot-path latency in `optimizer.py`/`emitter.py`/`validator.py` if replacing `type(x) is` with `isinstance`).
7. **Dependencies**: Ideally sequenced *after* or alongside P1-4 modularization for `compiler.py`; decompiler + `mlog/beta/__init__.pyi` can run independently right away.
8. **Likely affected modules**: `mlog/beta/__init__.pyi`, `mlog/decompiler/*.py`, `mlog/optimizer.py`, `mlog/emitter.py`, `mlog/validator.py`, `mlog/parser.py`, `mlog/compiler.py`, `src/` mirrors, `.github/workflows/ci.yml`.
9. **Acceptance criteria**: Progressive reduction to `0` `mypy` errors across `mlog/` without introducing `# type: ignore` blankets or regressing `tools/benchmark_compiler.py` performance; both `mlog/beta/__init__.pyi` edge cases resolved with regression tests.
10. **Required validation**: `mypy --no-native-parser --explicit-package-bases mlog/`, `ruff check .`, `isort --check-only .`, `tools/benchmark_compiler.py`, `python3 run_tests.py --all`.

---

### P2-1: PEP 604 Typing Migration (`UP007` / `UP045`) & Stub Template Modernization

1. **Existing behavior**: `pyproject.toml` ignores `UP007` (`224` sites of `Union[X, Y]`) and `UP045` (`1,326` sites of `Optional[X]`), totaling `1,550` legacy typing annotations across the repo now that `requires-python = ">=3.11"`. Generated stub templates in `mlog/metadata.py` (`L3326`, `L4127`, `L4281`) also still emit `typing.Dict`/`List`/`Tuple`.
2. **Actual limitation**: Style debt left intentionally from Python 3.9 era; prevents dropping the last 2 Ruff lint ignores in `pyproject.toml`.
3. **Evidence**: Live `ruff check --select UP007,UP045 --statistics .` (`1,326` `UP045` + `224` `UP007` = `1,550`, `1,546` safe-fixable); `mlog/metadata.py:3326`; Milestone B11 §5.
4. **Expected benefit**: Uniform Python 3.11+ typing style and zero Ruff lint ignores in `pyproject.toml` (pure-style commit kept strictly separate from logic changes).
5. **Implementation complexity**: Low (mechanical rewrite in a clean, quiet tree with zero concurrent feature branches; stub template cleanup deferred to a stub-regeneration branch).
6. **Regression risk**: Low (verify `mypy` parity, runtime annotations, and `48/50` mirror parity; do NOT mix with logic edits).
7. **Dependencies**: Must run when no other branches have large open diffs (huge horizontal touch across ~100 files).
8. **Likely affected modules**: `pyproject.toml`, `mlog/*.py`, `src/*.py`, `tests/*.py`, `tools/*.py`, `examples/*.py` (and separately `mlog/metadata.py` + 7 `.pyi` stubs if template modernization is included).
9. **Acceptance criteria**: `UP007` and `UP045` removed from `[tool.ruff.lint].ignore`; `ruff check .` and `isort --check-only .` exit `0`; `mypy` error count does not increase; `0` runtime behavior changes.
10. **Required validation**: `ruff check .`, `isort --check-only .`, `mypy` before/after comparison, mirror parity, `python3 run_tests.py --all`.

---

### P2-2: Compiler Ergonomics & Diagnostic Enhancements

1. **Existing behavior**:
   - `CompileError` formats as `filename:line:col: message` (`mlog/errors.py`) without source-line caret excerpts or structured diagnostic codes.
   - `compile_function_def` still emits a fallback trailing `set @counter __ret_<fn>` when every `if`/`elif`/`else` branch inside a function already returns (Milestone B finding).
   - `mlog/__all__` exposes `14` private `_XCallable` protocol classes (`_ControlCallable`..`_UnitLocateCallable`) alongside the public API.
2. **Actual limitation**: Harder CLI debugging on multi-line scripts, minor wasted instruction per all-returning function, and noisy `dir(mlog)` / autocomplete namespace.
3. **Evidence**: `mlog/errors.py:1-25`, Milestone B §4 open note, live `mlog.__all__` inspection (`14` private `_XCallable` entries).
4. **Expected benefit**: Cleaner developer diagnostics, tighter function codegen, and cleaner public namespace (evaluating deprecation before removing any `__all__` export to respect public API compatibility).
5. **Implementation complexity**: Low–Medium.
6. **Regression risk**: Low for source-caret opt-in / dead trailing return elimination (keep `str(CompileError)` prefix backward-compatible so existing error-message assertions stay green); Medium for `__all__` cleanup (must check `test_public_api_contracts.py` and SemVer impact).
7. **Dependencies**: Function dead-return cleanup should sequence after P0-1 and P1-4 (`compiler.py`).
8. **Likely affected modules**: `mlog/errors.py`, `mlog/compiler.py`, `mlog/__init__.py`, `src/` mirrors, `tests/`.
9. **Acceptance criteria**: Dead trailing `set @counter` omitted only when `_ir_range_always_terminates` proves all paths return; `CompileError` preserves `filename:line:col: message` contract; JVM + decompiler round-trip parity maintained.
10. **Required validation**: `ruff check .`, `isort --check-only .`, mirror parity, `python3 run_tests.py --all`.

---

### P2-3: Optimizer & Decompiler Internal Improvements

1. **Existing behavior**:
   - `TempRegisterReusePass` uses Python `set` operations in `analyze_liveness()`, which Milestone T identified as the primary remaining bottleneck on branch-heavy CFGs.
   - `SingleUseTempPropagationPass` and `TempRegisterReusePass` compute `_get_ir_defs_uses` independently (Milestones D/K).
   - `is_python_keyword()` is duplicated in `mlog/decompiler/structured_ir.py` and `mlog/decompiler/dataflow.py` (Milestone Q).
   - A function parameter named `raw` shadowing `raw("@unit")` inside a decompiled function body raises `CompileError` on round-trip (Milestone P).
2. **Actual limitation**: Suboptimal optimizer scaling on large branchy CFGs, duplicated helper logic in decompiler, and one rare decompiler round-trip edge case.
3. **Evidence**: Milestones D, K, P, Q, and T; `mlog/optimizer.py:1243`, `mlog/decompiler/{structured_ir,dataflow}.py`.
4. **Expected benefit**: Faster `optimize=True` compilation on large programs, cleaner decompiler internals, and improved round-trip soundness.
5. **Implementation complexity**: Medium.
6. **Regression risk**: Low–Medium (optimizer changes must pass the 165-case differential JVM equivalence suite).
7. **Dependencies**: Independent of compiler/infra branches (safe to run in parallel on `optimizer/` and `decompiler/` branches!).
8. **Likely affected modules**: `mlog/optimizer.py` (+ `src/`), `mlog/decompiler/{structured_ir,dataflow,naming}.py` (+ `src/`), `tests/test_milestone_r_*.py`, `tests/test_milestone_s_*.py`, `tests/test_milestone_p_*.py`.
9. **Acceptance criteria**: Measurable speedup in `tools/benchmark_compiler.py` (`eq=True`), `165/165` optimizer differential JVM cases pass, `is_python_keyword` single-sourced, `raw` param edge case tested.
10. **Required validation**: `tools/benchmark_compiler.py`, `ruff check .`, `isort --check-only .`, mirror parity, `python3 run_tests.py --all`.

---

### P2-4: `src/` Mirror-Parity Automation & Long-Term Lifecycle Plan

1. **Existing behavior**: `48` modules (`~50,000` LOC) are manually duplicated between `mlog/` and `src/` even though `src/__init__.py` already forwards all `src.<mod>` imports to `mlog.<mod>` via `sys.modules` and `76` test modules still import `src.*`.
2. **Actual limitation**: Every edit requires mirroring two files, doubling diff size, merge conflict surface, and maintenance cost.
3. **Evidence**: Parity check (`48/50` common identical, `src/__init__.py` forwarding shim), `76/140` test files importing `src.*`.
4. **Expected benefit**: Near-term: automated parity check + optional sync helper script eliminates human sync mistakes. Long-term: migrating internal tests from `src.*` to `mlog.*` prepares an eventual ADR to retire duplicated `src/*.py` files while keeping the `src/__init__.py` shim (breaking nothing for `from src.mlog import ...` users).
5. **Implementation complexity**: Low for automation & test migration; Medium + ADR required for retiring physical mirror files (MUST NOT break current mirror-parity invariant until explicitly approved).
6. **Regression risk**: Low for test-import migration (retain dedicated `test_src_compat` tests verifying `src.*` identity).
7. **Dependencies**: Mirror-parity test belongs in P1-2; test-import migration and lifecycle ADR are P2.
8. **Likely affected modules**: `tests/test_*.py` (76 files), `docs/adr/` (future ADR if retiring physical mirror).
9. **Acceptance criteria**: Mirror-parity invariant remains 100% preserved unless/until a new ADR explicitly deprecates physical copies; automated test enforces parity in CI.
10. **Required validation**: `ruff check .`, `isort --check-only .`, `python3 run_tests.py --all`.

---

### P2-5: JVM Harness Cleanliness (`tools/harness/MindustryHarness.java`)

1. **Existing behavior**: `appendObservableCoreState()` duplicates parts of the final-state dump block (Milestone Q); `GlobalVars.rand` is not reset in `resetWorld()` (Milestones R/S); `javac` emits `sun.misc.Unsafe` warnings (Milestones S/AL).
2. **Actual limitation**: Minor maintenance duplication and potential non-determinism for tests using `op rand`.
3. **Evidence**: `tools/harness/MindustryHarness.java`, Milestones Q, R, S, AL.
4. **Expected benefit**: Cleaner Java harness and deterministic `rand` behavior across daemon resets.
5. **Implementation complexity**: Low.
6. **Regression risk**: Low (must rebuild harness and pass all `735` JVM tests).
7. **Dependencies**: None.
8. **Likely affected modules**: `tools/harness/MindustryHarness.java`, `tests/test_harness_classpath.py`.
9. **Acceptance criteria**: `python3 tools/build_harness.py --test` passes cleanly; all `735` JVM tests pass without regression.
10. **Required validation**: `python3 tools/build_harness.py --test`, `python3 run_tests.py --jvm`.

---

### P3 (Postponed / Experimental / Future Research)

| ID | Candidate | Limitation & Evidence | Reason to Postpone |
| :--- | :--- | :--- | :--- |
| **P3-1** | **Python `3.15` Support** | Deferred in Milestone B9 (`3e09e67`); pre-release `3.15` lacked full toolchain/build-backend verification. | Wait until Python `3.15` RC/GA and stable `setuptools`, `build`, `mypy`, `ruff`, `isort` wheels ship. |
| **P3-2** | **Mindustry `v160.9`+ Baseline Promotion** | `v160.7` is default per ADR-006; `UnitAssembler.@config` changed on `v160.9`. | Strictly gated by ADR-006's 5 promotion criteria + explicit maintainer approval. |
| **P3-3** | **Recursive Functions (Software Call Stack)** | Rejected per ADR-003 because MLog has 1 scalar `__ret_<fn>` register and no call stack. | High instruction/memory cost against 1,000-instruction limit; requires a dedicated ADR + opt-in stack block design. |
| **P3-4** | **Interprocedural Optimizer Liveness / Cross-Block Coalescing** | Noted in Milestone C; current optimizer is conservative across function calls and block boundaries. | Low urgency until real-world register pressure warrants the soundness-proof complexity. |

### Explicitly Not Worth Implementing (Anti-Goals)

- **Mindustry v7 (`v146`) legacy compatibility**: Violates the v8-only architectural invariant.
- **Heap collections (`list`, `dict`, `set`), arbitrary classes, `try/except`, `async/await` at runtime**: Fundamentally incompatible with Mindustry's flat register + 1,000-instruction hardware model (`LocalArray`/`BlockArray` and `IntEnum` are the right abstractions).
- **Speculative `ForNode` recovery or irreducible-loop guessing in the decompiler**: Proven unsound in Milestones F and G; violates the Zero-Guessing contract (`UnstructuredNode` fallback).
- **Changing `optimize=False` default without an explicit major-version decision**: Violates backwards compatibility and current project invariants.
- **Binary compressed `LogicBlock` schematic serialization (`maxLinkNameLength = 64`)**: Explicitly out of vanilla plain-text MLog scope per ADR-006.

---

## 3. Shared-File Conflict Analysis & Dependency Map

Parallel branch safety in `mlog-py` is governed by **6 high-contention shared-file zones**:

| Conflict Zone | Files | Contending Workstreams | Rule |
| :--- | :--- | :--- | :--- |
| **Z1: Compiler Core** | `mlog/compiler.py`, `src/compiler.py`, `mlog/parser.py`, `src/parser.py` | P0-1, P1-4 (compiler), P1-5 (compiler mypy), P2-2 | **Strictly sequential** — only one active branch modifies `compiler.py` at a time. |
| **Z2: Registry & 7 Generated Stubs** | `mlog/metadata.py`, `mlog/mlog_registry.py`, `src/` mirrors, all 7 `.pyi` stubs | P1-1 (`Vars.queries`), P2-1 (stub templates) | **Strictly sequential** — never run two stub-regenerating branches in parallel. |
| **Z3: Public API & Mirror Entrypoints** | `mlog/__init__.py`, `src/mlog.py`, `src/__init__.py` | P1-4 (new submodules), P2-2 (`__all__`) | Coordinate merges cleanly; keep `mlog/__init__.py == src/mlog.py`. |
| **Z4: Repo-Wide Style / Formatting** | `pyproject.toml`, ~100 `.py` files | P2-1 (`UP007`/`UP045`) | **Solo barrier branch** — merge only when other feature branches are quiescent. |
| **Z5: Test Runner & CI Workflows** | `run_tests.py`, `.github/workflows/ci.yml`, `.github/workflows/publish.yml` | P1-2 (skip hygiene), P1-3 (publish.yml), P1-5 (CI mypy) | Keep `ci.yml` (`P1-2`) and `publish.yml` (`P1-3`) cleanly separated. |
| **Z6: Content Dataflow & Decompiler Structurer** | `mlog/content_dataflow.py`, `mlog/decompiler/structurer.py` (+ `src/`) | P0-2, P1-4 (dataflow/structurer), P1-5, P2-3 | **Non-overlapping** with Z1/Z2/Z5; sequential within each subsystem. |

```mermaid
flowchart LR
    M1["Milestone 1\nDocs Cleanup & Plan\n(main stable)"]

    subgraph W1["Wave 1: Parallel-Safe Start"]
        B1["fix/messaging-cutscene-validation\n(P0-1 · Z1)"]
        B2["fix/content-exception-narrowing\n(P0-2 · content_cache/analyzer)"]
        B3["infra/ci-test-hygiene\n(P1-2 · Z5)"]
        B4["infra/sdist-packaging-hygiene\n(P1-3 · MANIFEST/publish.yml)"]
        B5["optimizer/liveness-and-defuse\n(P2-3 · optimizer.py)"]
        B6["decompiler/cleanup-and-mypy\n(P1-5 + P2-3 · decompiler/)"]
    end

    subgraph W2["Wave 2: Sequential High-Contention"]
        B7["runtime/vars-queries-token\n(P1-1 · Z2 + 7 stubs)"]
        B8["compiler/modularize-lowering\n(P1-4 · Z1 + Z3)"]
        B9["infra/mypy-core-typing\n(P1-5 · Z1/optimizer/beta.pyi)"]
        B10["compiler/ergonomics-diagnostics\n(P2-2 · Z1)"]
    end

    subgraph W3["Wave 3: Repo-Wide Solo Barrier"]
        B11["infra/pep604-typing-style\n(P2-1 · Z4 ~100 files)"]
    end

    M1 --> B1 & B2 & B3 & B4 & B5 & B6
    B1 --> B8
    B3 --> B8
    B3 --> B7
    B5 --> B9
    B6 --> B9
    B8 --> B9
    B8 --> B10
    B7 & B9 & B10 --> B11
```

---

## 4. Proposed Branch Architecture

`main` remains stable and always releasable. All implementation work happens on scoped branches using standardized prefixes (`fix/`, `feature/`, `compiler/`, `optimizer/`, `decompiler/`, `runtime/`, `infra/`, `docs/`).

> [!NOTE]
> Three legacy local branches (`feature/array`, `feature/aug-assign`, `feature/constant-folding`) are already 100% merged into `main` (`git branch --no-merged main` is empty) and exist only locally; they can be pruned later when the maintainer wishes, without affecting `main`.

### Branch Specifications

#### 1. `fix/messaging-cutscene-validation` *(Recommended First Branch — P0-1)*
- **Purpose**: Validate literal `message()` types and `cutscene()` actions at compile time and fix the masked `B017` test assertions.
- **Scope**: Compiler/parser literal validation for `message` and `cutscene`, typo suggestions, and proper `CompileError` tests.
- **Deliverables**: Validation checks in `mlog/` + `src/`, fixed `tests/test_tier4_messaging_and_cutscene.py` (`0` `B017` ignores), focused unit + JVM regression tests.
- **Dependencies**: None.
- **Expected files/modules affected**: `mlog/compiler.py`, `src/compiler.py`, `mlog/parser.py`, `src/parser.py`, `tests/test_tier4_messaging_and_cutscene.py`.
- **Risk level**: Low.
- **Validation requirements**: `ruff check .`, `isort --check-only .`, mirror parity diff, `python3 run_tests.py --all`, verify 7 `.pyi` stubs unchanged.
- **Merge prerequisites**: Green CI (`6/6` jobs including `lint` and `jvm-v160-7`), zero regressions on `test_decompiler_full_coverage.py`.
- **Parallel development safety**: **Safe** alongside `fix/content-exception-narrowing`, `infra/ci-test-hygiene`, `infra/sdist-packaging-hygiene`, `optimizer/liveness-and-defuse`, and `decompiler/cleanup-and-mypy`. **Unsafe** alongside any other `compiler.py`/`parser.py` branch.

#### 2. `fix/content-exception-narrowing` *(P0-2)*
- **Purpose**: Replace overly broad `except Exception:` in cache cleanup and fix non-parse error misattribution in content analysis.
- **Scope**: Narrow `OSError` handling in `content_cache.py` and accurate skip-reason classification in `content_analyzer.py`.
- **Deliverables**: Updated `content_cache.py` & `content_analyzer.py` (+ `src/` mirrors) and targeted error-classification regression tests.
- **Dependencies**: None.
- **Expected files/modules affected**: `mlog/content_cache.py`, `src/content_cache.py`, `mlog/content_analyzer.py`, `src/content_analyzer.py`, `tests/test_content_cache*.py`, `tests/test_project_content_analysis.py`.
- **Risk level**: Low.
- **Validation requirements**: `ruff check .`, `isort --check-only .`, `mypy --no-native-parser` on content modules, mirror parity, `python3 run_tests.py --fast`.
- **Merge prerequisites**: Green CI, all graceful-degradation cache tests pass.
- **Parallel development safety**: **Safe** with all Wave 1 branches (zero file overlap).

#### 3. `infra/ci-test-hygiene` *(P1-2)*
- **Purpose**: Separate the 9 Mindustry-dependent tests out of `--fast` into `--jvm`, add an automated mirror-parity test, stabilize `test_linear_scaling_and_memory`, and run/verify `mindustry-v160-9.yml`.
- **Scope**: `run_tests.py`, test tier split, new `tests/test_mirror_parity.py`, multi-trial median in scaling test.
- **Deliverables**: Zero Mindustry skips in `--fast` CI, `744`+ tests executed in `--jvm`, automated `mlog/`↔`src/` + 7-stub parity guard.
- **Dependencies**: None.
- **Expected files/modules affected**: `run_tests.py`, `tests/test_mirror_parity.py`, `tests/test_{block,local,unified}_array*.py`, `tests/test_int_enum*.py`, `tests/test_p5_remediation*.py`, `tests/test_content_api*.py`, scaling test file.
- **Risk level**: Low.
- **Validation requirements**: `ruff check .`, `isort --check-only .`, `python3 run_tests.py --fast`, `python3 run_tests.py --jvm`, `python3 run_tests.py --all`, manual `workflow_dispatch` on `mindustry-v160-9.yml`.
- **Merge prerequisites**: Green CI (`6/6` jobs, `0` Mindustry skips in `test-matrix`, `0` skips in `jvm-v160-7`).
- **Parallel development safety**: **Safe** with all Wave 1 branches (avoid editing `test_tier4_messaging_and_cutscene.py` or `publish.yml`).

#### 4. `infra/sdist-packaging-hygiene` *(P1-3)*
- **Purpose**: Remove `src/mlog.pyi` from sdist builds and strengthen `.github/workflows/publish.yml` with sdist smoke testing and tag-version verification.
- **Scope**: `MANIFEST.in`, `.github/workflows/publish.yml`, `tests/test_packaging_and_wheel.py`.
- **Deliverables**: Zero `src/` files in both wheel and sdist; verified sdist clean-venv install in publish workflow.
- **Dependencies**: None.
- **Expected files/modules affected**: `MANIFEST.in`, `.github/workflows/publish.yml`, `tests/test_packaging_and_wheel.py`.
- **Risk level**: Low.
- **Validation requirements**: `python3 -m build`, clean-venv wheel & sdist smoke tests, `tests/test_packaging_and_wheel.py`, `ruff check .`, `isort --check-only .`.
- **Merge prerequisites**: Green CI, verified `0` `src/` entries in sdist tarball.
- **Parallel development safety**: **Safe** with all Wave 1 branches.

#### 5. `decompiler/cleanup-and-mypy` *(P1-5 decompiler slice + P2-3 decompiler items)*
- **Purpose**: Eliminate all `49` internal `mypy` errors across `mlog/decompiler/`, deduplicate `is_python_keyword()`, and handle the `raw`-parameter shadowing round-trip edge case.
- **Scope**: `mlog/decompiler/*.py` and `src/decompiler/*.py` only (no compiler/stub changes).
- **Deliverables**: `0` `mypy` errors under `mlog/decompiler/`, single `is_python_keyword` helper, regression tests for `raw`-param round-trip.
- **Dependencies**: None.
- **Expected files/modules affected**: `mlog/decompiler/{structurer,dataflow,function_analyzer,dsl_symbols,naming,function_ir,structured_ir}.py`, `src/decompiler/` mirrors, `tests/test_milestone_p_*.py`.
- **Risk level**: Low–Medium (must uphold zero-guessing contract and 32-file corpus parity).
- **Validation requirements**: `mypy --no-native-parser --explicit-package-bases mlog/decompiler/`, `ruff check .`, `isort --check-only .`, mirror parity, `python3 run_tests.py --all`.
- **Merge prerequisites**: Green CI + `32/32` corpus parity + `0` `mypy` errors in `mlog/decompiler/`.
- **Parallel development safety**: **Safe** with all other Wave 1 branches.

#### 6. `optimizer/liveness-and-defuse` *(P2-3 optimizer slice)*
- **Purpose**: Optimize `TempRegisterReusePass` (`analyze_liveness()` bitsets) and share def-use metadata safely while preserving exact `optimize=True` equivalence.
- **Scope**: `mlog/optimizer.py` and `src/optimizer.py` only; `optimize=False` default untouched.
- **Deliverables**: Faster `optimize=True` benchmarks on branch-heavy CFGs with `100%` equivalence across `165` JVM differential cases.
- **Dependencies**: None.
- **Expected files/modules affected**: `mlog/optimizer.py`, `src/optimizer.py`, `tests/test_ir_optimizer.py`, `tests/test_milestone_t_perf.py`.
- **Risk level**: Medium.
- **Validation requirements**: `tools/benchmark_compiler.py` (`eq=True`), `165/165` differential JVM suite, `ruff check .`, `isort --check-only .`, mirror parity, `python3 run_tests.py --all`.
- **Merge prerequisites**: Green CI + zero semantic divergence on JVM + measurable benchmark improvement.
- **Parallel development safety**: **Safe** with all Wave 1 branches; **must merge before** `infra/mypy-core-typing` touches `optimizer.py`.

#### 7. `runtime/vars-queries-token` *(P1-1 — Wave 2)*
- **Purpose**: Export `Vars.queries` (`@queries`) in the registry, metadata, and generated stubs to reach 53/53 full typed opcode coverage.
- **Scope**: Verify upstream Mindustry `v160.7` `@queries` semantics, add to `mlog_registry.py` + `metadata.py`, regenerate all 7 `.pyi` stubs, update docs and JVM tests.
- **Deliverables**: Typed `Vars.queries`, regenerated 7 `.pyi` stubs, updated `docs/mlog-command-coverage.md` & `docs/compiler.md`, World Processor JVM tests.
- **Dependencies**: Merge `infra/ci-test-hygiene` first; requires explicit approval for stub regeneration.
- **Expected files/modules affected**: `mlog/mlog_registry.py`, `mlog/metadata.py`, `src/` mirrors, all 7 generated `.pyi` stubs, `docs/mlog-command-coverage.md`, `docs/compiler.md`, `tests/test_vars_api.py`, `tests/test_tier4_world_state.py`.
- **Risk level**: Medium (touches all 7 generated stubs).
- **Validation requirements**: `python3 -m mlog.metadata`, `ruff check .`, `isort --check-only .`, mirror parity, `tests/test_imports_and_stub.py`, `tests/test_public_api_contracts.py`, `python3 run_tests.py --all`.
- **Merge prerequisites**: Green CI, stub parity verified, zero breaking public API diffs.
- **Parallel development safety**: **Unsafe** with any branch touching `metadata.py`, `mlog_registry.py`, or `.pyi` stubs.

#### 8. `compiler/modularize-lowering` *(P1-4 — Wave 2)*
- **Purpose**: Extract cohesive internal submodules from `mlog/compiler.py` (`compile_call` 1,667 LOC and namespace method handlers) without altering any emitted MLog or public API.
- **Scope**: Pure structural extraction in `mlog/` + `src/` mirrors + `src/__init__.py` forwarding list.
- **Deliverables**: Smaller, reviewable compiler modules with 100% byte-identical MLOG output across all examples, tests, and benchmarks.
- **Dependencies**: Must follow `fix/messaging-cutscene-validation` and `infra/ci-test-hygiene`.
- **Expected files/modules affected**: `mlog/compiler.py`, new internal `mlog/_compiler_*.py` modules, `src/` mirrors, `src/__init__.py`.
- **Risk level**: Medium.
- **Validation requirements**: Byte-identical output check across `tools/benchmark_compiler.py` (`20/20`), `ruff check .`, `isort --check-only .`, mirror parity, `python3 run_tests.py --all`.
- **Merge prerequisites**: Green CI, zero latency regression (`<= 3%`), `100%` mirror parity.
- **Parallel development safety**: **Strictly sequential** on `compiler.py`; safe alongside unrelated `content_dataflow.py` or `harness` work.

#### 9. `infra/mypy-core-typing` *(P1-5 remaining slices — Wave 2)*
- **Purpose**: Fix `mlog/beta/__init__.pyi` overload edge cases and burn down remaining `mypy` errors in `validator.py`, `emitter.py`, `mindustry_validator.py`, `optimizer.py`, `parser.py`, and `compiler.py`, then wire `mypy` into CI.
- **Scope**: Typing annotations and narrowings without changing runtime behavior or regressing hot-path speed.
- **Deliverables**: Package-wide clean `mypy --no-native-parser --explicit-package-bases mlog/`, fixed `mlog/beta/__init__.pyi` edge cases, CI `mypy` gate.
- **Dependencies**: Must follow `decompiler/cleanup-and-mypy`, `optimizer/liveness-and-defuse`, and `compiler/modularize-lowering`.
- **Expected files/modules affected**: `mlog/beta/__init__.pyi`, `mlog/{compiler,optimizer,parser,validator,emitter,mindustry_validator,metadata,comments}.py`, `src/` mirrors, `.github/workflows/ci.yml`, `tests/test_unified_array.py`.
- **Risk level**: Medium.
- **Validation requirements**: `mypy --no-native-parser --explicit-package-bases mlog/`, `tools/benchmark_compiler.py`, `ruff check .`, `isort --check-only .`, mirror parity, `python3 run_tests.py --all`.
- **Merge prerequisites**: Green CI with `0` `mypy` errors on `mlog/`.
- **Parallel development safety**: **Sequential** on core compiler/optimizer files.

#### 10. `compiler/ergonomics-diagnostics` *(P2-2 — Wave 2)*
- **Purpose**: Eliminate dead trailing `set @counter __ret_<fn>` in all-returning functions and add optional source-snippet diagnostics in `errors.py`.
- **Scope**: `mlog/compiler.py`, `mlog/errors.py`, `src/` mirrors, tests.
- **Deliverables**: Tighter function bytecode + opt-in formatted error snippets preserving `CompileError` string prefix contract.
- **Dependencies**: Must follow `compiler/modularize-lowering`.
- **Expected files/modules affected**: `mlog/compiler.py`, `mlog/errors.py`, `src/` mirrors, `tests/`.
- **Risk level**: Low–Medium.
- **Validation requirements**: `ruff check .`, `isort --check-only .`, mirror parity, `python3 run_tests.py --all`.
- **Merge prerequisites**: Green CI, zero breaking changes to existing `CompileError` tests.
- **Parallel development safety**: **Sequential** on `compiler.py`.

#### 11. `infra/pep604-typing-style` *(P2-1 — Wave 3 Solo Barrier)*
- **Purpose**: Migrate all `1,550` `Union`/`Optional` annotations (`UP007`/`UP045`) to Python `3.11+` `X | Y` / `X | None` syntax and remove both ignores from `pyproject.toml`.
- **Scope**: Pure mechanical style refactor across the repository (zero logic changes).
- **Deliverables**: `pyproject.toml` with zero Ruff lint ignores; `ruff check .` and `isort --check-only .` exit `0`.
- **Dependencies**: Run as a **solo barrier branch** after Wave 2 merges so no active branch suffers massive cross-file rebase conflicts.
- **Expected files/modules affected**: `pyproject.toml`, ~100 `.py` files across `mlog/`, `src/`, `tests/`, `tools/`, `examples/`.
- **Risk level**: Low (if strictly mechanical and isolated).
- **Validation requirements**: `ruff check .`, `isort --check-only .`, `mypy` parity check, mirror parity, `python3 run_tests.py --all`.
- **Merge prerequisites**: Green CI, zero behavioral diff, verified `7/7` generated stubs unchanged.
- **Parallel development safety**: **Unsafe** in parallel — must execute alone against quiet `main`.

*(Optional independent Wave 2 branches: `infra/jvm-harness-cleanup` for P2-5 `MindustryHarness.java`, and `compiler/modularize-content-dataflow` for P1-4 `content_dataflow.py` — both have zero file overlap with `compiler.py`.)*

---

## 5. Prioritized Roadmap & Recommended First Branch

| Wave | Branches | Execution Mode | Goals |
| :--- | :--- | :--- | :--- |
| **Wave 1 (Immediate)** | **`fix/messaging-cutscene-validation`** *(Start Here)*<br>`fix/content-exception-narrowing`<br>`infra/ci-test-hygiene`<br>`infra/sdist-packaging-hygiene`<br>`decompiler/cleanup-and-mypy`<br>`optimizer/liveness-and-defuse` | **Up to 6 safe parallel streams** (zero shared-file overlap) | Eliminate all P0 defects, enforce mirror parity & zero Mindustry skips in CI, clean up sdist, verify `v160.9` workflow, clean decompiler `mypy` + optimizer liveness. |
| **Wave 2 (Sequential Core)** | `runtime/vars-queries-token` → `compiler/modularize-lowering` → `infra/mypy-core-typing` → `compiler/ergonomics-diagnostics` *(+ independent `infra/jvm-harness-cleanup`)* | **Sequential on Z1/Z2**, parallel only for disjoint subsystems | Reach 53/53 typed opcode parity (`Vars.queries`), break up `compiler.py` monolith, achieve full package `mypy` cleanliness, improve compiler ergonomics. |
| **Wave 3 (Solo Barrier)** | `infra/pep604-typing-style` | **Solo branch** | Complete `UP007`/`UP045` (`1,550` sites) and reach zero Ruff lint ignores. |
| **Postponed (P3)** | Python `3.15`, Mindustry `v160.9` promotion, software call stack, interprocedural optimizer | **Deferred** | Revisit only when upstream prerequisites or explicit ADRs are met. |

### Recommended First Implementation Branch: `fix/messaging-cutscene-validation`

Start with **`fix/messaging-cutscene-validation`** because:
1. It fixes the **highest-severity verified correctness defect (P0-1)** — silent compilation of invalid `message` and `cutscene` tokens masked by `# noqa: B017` `AttributeError` tests.
2. It has a **small, tightly bounded diff** (`mlog/compiler.py`, `mlog/parser.py`, `src/` mirrors, `tests/test_tier4_messaging_and_cutscene.py`), touches **zero** generated `.pyi` stubs, and preserves all public API and `optimize=False` invariants.
3. Landing it first clears `compiler.py` before any Wave 2 compiler refactoring (`compiler/modularize-lowering`), while `infra/ci-test-hygiene`, `fix/content-exception-narrowing`, and `infra/sdist-packaging-hygiene` can safely execute in parallel with zero merge conflicts.

**Release Versioning Policy**: No version number (`v0.12.0`, `v0.11.1`, etc.) is assigned in advance. When a release cut is eventually decided, SemVer will be chosen strictly from the actual merged branch set (e.g., patch if only `fix/`/`infra/` landed; minor if `runtime/vars-queries-token` or new compiler features landed).
